from fastapi.testclient import TestClient
import app
c=TestClient(app.app)
payload={"model":"auto","messages":[{"role":"user","content":"hello"}]}
def test_completion():
 r=c.post("/v1/chat/completions",json=payload).json()
 assert r["choices"][0]["message"]["content"]=="Mock response: hello"
def test_fallback(monkeypatch):
 def fake(p,m):
  if p=="mock-fast": raise RuntimeError("unavailable")
  return "fallback"
 monkeypatch.setattr(app,"complete",fake)
 assert c.post("/v1/chat/completions",json=payload).json()["model"]=="mock-reliable"
def test_stream_rejection():
 assert c.post("/v1/chat/completions",json={**payload,"stream":True}).status_code==400
def test_total_failure(monkeypatch):
 def fail(p,m): raise RuntimeError("unavailable")
 monkeypatch.setattr(app,"complete",fail)
 assert c.post("/v1/chat/completions",json=payload).status_code==503

def test_live_provider_auth_and_failure(monkeypatch):
 monkeypatch.setattr(app,"live_config",lambda:("https://example.test/v1/chat/completions","test-model","upstream-secret","gateway-secret"))
 calls=[]
 def fake(messages,config):
  calls.append(messages[0].content)
  return "upstream answer"
 monkeypatch.setattr(app,"live_complete",fake)
 live={**payload,"model":"live"}
 assert c.post("/v1/chat/completions",json=live).status_code==401
 assert not calls
 headers={"Authorization":"Bearer gateway-secret"}
 r=c.post("/v1/chat/completions",json=live,headers=headers).json()
 assert r["model"]=="test-model" and r["choices"][0]["message"]["content"]=="upstream answer"
 assert calls==["hello"]
 def fail(*args): raise RuntimeError("secret upstream error")
 monkeypatch.setattr(app,"live_complete",fail)
 r=c.post("/v1/chat/completions",json=live,headers=headers)
 assert r.status_code==503 and "secret" not in r.text

def test_upstream_adapter(monkeypatch):
 import httpx
 real_client=httpx.Client
 def handler(request):
  import json
  assert request.headers["Authorization"]=="Bearer upstream-secret"
  assert json.loads(request.content)["model"]=="test-model"
  return httpx.Response(200,json={"choices":[{"message":{"content":"ok"}}]})
 monkeypatch.setattr(app.httpx,"Client",lambda **kwargs:real_client(transport=httpx.MockTransport(handler),**kwargs))
 assert app.live_complete([app.Message(role="user",content="hello")],("https://example.test/v1/chat/completions","test-model","upstream-secret","gateway-secret"))=="ok"

def test_config_requires_https_and_keys(monkeypatch):
 for key,value in {"ROUTE_UPSTREAM_URL":"http://example.test/v1/chat/completions","ROUTE_UPSTREAM_MODEL":"model","ROUTE_UPSTREAM_KEY":"secret","ROUTE_GATEWAY_KEY":"gateway"}.items():
  monkeypatch.setenv(key,value)
 assert app.live_config() is None
 monkeypatch.setenv("ROUTE_UPSTREAM_URL","https://example.test/v1/chat/completions")
 assert app.live_config() is not None
 monkeypatch.delenv("ROUTE_GATEWAY_KEY")
 assert app.live_config() is None
