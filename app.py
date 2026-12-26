from uuid import uuid4
from time import time
from threading import Lock
from fastapi import FastAPI, HTTPException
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
def complete(provider,messages):
    last=next((m.content for m in reversed(messages) if m.role=="user"),"")
    return "Mock response: "+last
def increment(k):
    with lock: counts[k]+=1
@app.get("/v1/models")
def models():
    return {"object":"list","data":[{"id":k,"object":"model","owned_by":"local-demo"} for k in ROUTES]}
@app.post("/v1/chat/completions")
def chat(r:Chat):
    if r.stream: raise HTTPException(400,"Streaming is unsupported")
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
