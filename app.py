import os
import secrets
import httpx
from urllib.parse import urlsplit
from uuid import uuid4
from time import time
from threading import Lock
from fastapi import FastAPI, HTTPException, Header
from pydantic import BaseModel, Field
from typing import Literal
app=FastAPI(title="Route",version="0.1.0")
ROUTES={"auto":["mock-fast","mock-reliable"],"reliable":["mock-reliable"]}
counts={"requests":0,"fallbacks":0,"failures":0}
lock=Lock()
class Message(BaseModel):
    role:Literal["system","user","assistant"]
    content:str=Field(max_length=20000)
class Chat(BaseModel):
    model:str="auto"
    messages:list[Message]=Field(min_length=1,max_length=100)
    stream:bool=False
def live_config():
    url=os.getenv("ROUTE_UPSTREAM_URL","")
    model=os.getenv("ROUTE_UPSTREAM_MODEL","")
    key=os.getenv("ROUTE_UPSTREAM_KEY","")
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

def live_complete(messages, config):
    url,model,key,_=config
    payload={"model":model,"messages":[m.model_dump() for m in messages],"stream":False}
    try:
        with httpx.Client(timeout=httpx.Timeout(20.0,connect=5.0), follow_redirects=False, trust_env=False) as client:
            response=client.post(url,json=payload,headers={"Authorization":"Bearer "+key})
            response.raise_for_status()
            data=response.json()
        content=data["choices"][0]["message"]["content"]
        if not isinstance(content,str):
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
    return {"object":"list","data":[{"id":k,"object":"model","owned_by":"local-demo"} for k in [*ROUTES, *(["live"] if live_config() else [])]]}
@app.post("/v1/chat/completions")
def chat(r:Chat, authorization: str | None=Header(default=None)):
    if r.stream: raise HTTPException(400,"Streaming is unsupported")
    if r.model=="live":
        config=live_config()
        if not config:
            raise HTTPException(503,"Live provider is not configured")
        if not secrets.compare_digest((authorization or "").encode(),("Bearer "+config[3]).encode()):
            raise HTTPException(401,"Invalid gateway credential")
        increment("requests")
        try:
            content=live_complete(r.messages,config)
        except RuntimeError:
            increment("failures")
            raise HTTPException(503,"Live provider unavailable")
        return {"id":"chatcmpl-"+uuid4().hex,"object":"chat.completion","created":int(time()),"model":config[1],"choices":[{"index":0,"message":{"role":"assistant","content":content},"finish_reason":"stop"}]}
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
