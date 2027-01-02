import os
import json
import secrets
import httpx
from urllib.parse import urlsplit
from uuid import uuid4
from time import time, monotonic
from threading import Lock, BoundedSemaphore
from fastapi import FastAPI, HTTPException, Header
from pydantic import BaseModel, Field
from typing import Literal
app=FastAPI(title="Route",version="0.1.0")
ROUTES={"auto":["mock-fast","mock-reliable"],"reliable":["mock-reliable"]}
counts={"requests":0,"fallbacks":0,"failures":0}
lock=Lock()
live_health={"identity":None,"failures":0,"open_until":0.0,"probe":False,"successes":0,"rejected":0,"generation":0}
LIVE_FAILURE_THRESHOLD=3
LIVE_COOLDOWN_SECONDS=30
LIVE_MAX_IN_FLIGHT=4
live_slots=BoundedSemaphore(LIVE_MAX_IN_FLIGHT)

def reserve_live(config, health=None):
    health=live_health if health is None else health
    identity=(config[0],config[1])
    with lock:
        if health["identity"]!=identity:
            health.update(identity=identity,failures=0,open_until=0.0,probe=False,successes=0,rejected=0,generation=health.get("generation",0)+1)
        now=monotonic()
        if health["open_until"]>now or health["probe"]:
            health["rejected"]+=1
            return None
        if health["open_until"]:
            health["probe"]=True
        return (identity,health.get("generation",0))

def finish_live(reservation, ok, health=None):
    health=live_health if health is None else health
    with lock:
        identity,generation=reservation
        if health["identity"]!=identity or health.get("generation",0)!=generation:
            return
        health["probe"]=False
        if ok:
            health.update(failures=0,open_until=0.0,successes=health["successes"]+1)
        else:
            health["failures"]+=1
            if health["failures"]>=LIVE_FAILURE_THRESHOLD:
                health["open_until"]=monotonic()+LIVE_COOLDOWN_SECONDS
                health["generation"]=generation+1
class Message(BaseModel):
    role:Literal["system","user","assistant"]
    content:str=Field(max_length=20000)
class Chat(BaseModel):
    model:str="auto"
    messages:list[Message]=Field(min_length=1,max_length=100)
    stream:bool=False
def provider_config(prefix):
    url=os.getenv(prefix+"_URL","")
    model=os.getenv(prefix+"_MODEL","")
    key=os.getenv(prefix+"_KEY","")
    gateway_key=os.getenv("ROUTE_GATEWAY_KEY","")
    if not all((url,model,key,gateway_key)):
        return None
    try:
        parts=urlsplit(url)
        if parts.scheme!="https" or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
            return None
    except ValueError:
        return None
    return url,model,key,gateway_key

def live_config():
    return provider_config("ROUTE_UPSTREAM")

def backup_config():
    return provider_config("ROUTE_BACKUP")

backup_health=dict(live_health)

def live_complete(messages, config):
    url,model,key,_=config
    payload={"model":model,"messages":[m.model_dump() for m in messages],"stream":False}
    try:
        with httpx.Client(timeout=httpx.Timeout(20.0,connect=5.0), follow_redirects=False, trust_env=False) as client:
            raw=bytearray()
            with client.stream("POST",url,json=payload,headers={"Authorization":"Bearer "+key}) as response:
                response.raise_for_status()
                for chunk in response.iter_bytes():
                    if len(raw)+len(chunk)>1_000_000:
                        raise ValueError("Response exceeds limit")
                    raw.extend(chunk)
            data=json.loads(raw)
        content=data["choices"][0]["message"]["content"]
        if not isinstance(content,str) or not content.strip():
            raise ValueError("Invalid content")
        return content
    except (httpx.HTTPError,ValueError,KeyError,IndexError,TypeError):
        raise RuntimeError("Upstream unavailable") from None

def complete(provider,messages):
    last=next((m.content for m in reversed(messages) if m.role=="user"),"")
    return "Mock response: "+last
def increment(k):
    with lock: counts[k]+=1
@app.get("/v1/models")
def models():
    return {"object":"list","data":[{"id":k,"object":"model","owned_by":"local-demo"} for k in [*ROUTES, *(["live"] if live_config() else []), *(["live-fallback"] if live_config() and backup_config() else [])]]}
@app.post("/v1/chat/completions")
def chat(r:Chat, authorization: str | None=Header(default=None)):
    if r.stream: raise HTTPException(400,"Streaming is unsupported")
    if r.model in ("live","live-fallback"):
        config=live_config()
        if not config:
            raise HTTPException(503,"Live provider is not configured")
        if not secrets.compare_digest((authorization or "").encode(),("Bearer "+config[3]).encode()):
            raise HTTPException(401,"Invalid gateway credential")
        if sum(len(m.content.encode("utf-8")) for m in r.messages)>100_000:
            raise HTTPException(413,"Live request exceeds 100 KB")
        if not live_slots.acquire(blocking=False):
            raise HTTPException(429,"Live provider capacity reached",headers={"Retry-After":"1"})
        try:
            if r.model=="live-fallback":
                backup=backup_config()
                if not backup or backup[:2]==config[:2]:
                    raise HTTPException(503,"Distinct backup provider not configured")
                reservation=reserve_live(config)
                if reservation is None:
                    increment("fallbacks")
                    return live_chat(r,backup,health=backup_health)
                return live_chat(r,config,reservation=reservation)
            return live_chat(r,config)
        finally:
            live_slots.release()
    return mock_chat(r)

def live_chat(r,config,health=None,reservation=None):
        increment("requests")
        reservation=reservation or reserve_live(config,health)
        if reservation is None:
            increment("failures")
            raise HTTPException(503,"Live provider circuit open",headers={"Retry-After":str(LIVE_COOLDOWN_SECONDS)})
        success=False
        try:
            content=live_complete(r.messages,config)
            success=True
        except RuntimeError:
            increment("failures")
            raise HTTPException(503,"Live provider unavailable")
        finally:
            finish_live(reservation,success,health)
        return {"id":"chatcmpl-"+uuid4().hex,"object":"chat.completion","created":int(time()),"model":config[1],"choices":[{"index":0,"message":{"role":"assistant","content":content},"finish_reason":"stop"}]}
def mock_chat(r):
    if r.model not in ROUTES: raise HTTPException(404,"Unknown model")
    increment("requests")
    for i,p in enumerate(ROUTES[r.model]):
        if i: increment("fallbacks")
        try: content=complete(p,r.messages)
        except RuntimeError: continue
        return {"id":"chatcmpl-"+uuid4().hex,"object":"chat.completion","created":int(time()),"model":p,"choices":[{"index":0,"message":{"role":"assistant","content":content},"finish_reason":"stop"}]}
    increment("failures")
    raise HTTPException(503,"All providers unavailable")
@app.get("/metrics")
def metrics():
    with lock: return dict(counts)

@app.get("/health/live")
def live_status(authorization: str | None=Header(default=None)):
    return provider_status(live_config(),live_health,authorization)

@app.get("/health/live/backup")
def backup_status(authorization: str | None=Header(default=None)):
    return provider_status(backup_config(),backup_health,authorization)

def provider_status(config,health,authorization):
    if not config:
        return {"configured":False}
    if not secrets.compare_digest((authorization or "").encode(),("Bearer "+config[3]).encode()):
        raise HTTPException(401,"Invalid gateway credential")
    with lock:
        if health["identity"]!=(config[0],config[1]):
            return {"configured":True,"state":"closed","consecutive_failures":0,"successes":0,"rejected":0}
        remaining=max(0,health["open_until"]-monotonic())
        state="open" if remaining else ("half_open" if health["open_until"] else "closed")
        return {"configured":True,"state":state,"consecutive_failures":health["failures"],
                "retry_after_seconds":round(remaining,2),"successes":health["successes"],"rejected":health["rejected"]}
