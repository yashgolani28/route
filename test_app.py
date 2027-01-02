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

def test_live_circuit_breaker(monkeypatch):
 config=("https://circuit.example.test/v1/chat/completions","test","upstream","gateway")
 monkeypatch.setattr(app,"live_config",lambda:config)
 now=[100.0]
 monkeypatch.setattr(app,"monotonic",lambda:now[0])
 calls=[]
 def fail(*args):
  calls.append(1)
  raise RuntimeError("down")
 monkeypatch.setattr(app,"live_complete",fail)
 live={**payload,"model":"live"}
 headers={"Authorization":"Bearer gateway"}
 for _ in range(3):
  assert c.post("/v1/chat/completions",json=live,headers=headers).status_code==503
 r=c.post("/v1/chat/completions",json=live,headers=headers)
 assert r.headers["retry-after"]=="30" and len(calls)==3
 assert c.get("/health/live").status_code==401
 assert c.get("/health/live",headers=headers).json()["state"]=="open"
 now[0]+=31
 monkeypatch.setattr(app,"live_complete",lambda *args:"recovered")
 assert c.post("/v1/chat/completions",json=live,headers=headers).status_code==200
 assert c.get("/health/live",headers=headers).json()["state"]=="closed"

def test_upstream_response_size_and_empty_content(monkeypatch):
 import httpx
 real_client=httpx.Client
 responses=iter([httpx.Response(200,content=b"x"*1_000_001),httpx.Response(200,json={"choices":[{"message":{"content":" "}}]})])
 monkeypatch.setattr(app.httpx,"Client",lambda **kwargs:real_client(transport=httpx.MockTransport(lambda req:next(responses)),**kwargs))
 for _ in range(2):
  try:
   app.live_complete([app.Message(role="user",content="hello")],("https://example.test/v1/chat/completions","test","secret","gateway"))
   raise AssertionError("Invalid upstream response accepted")
  except RuntimeError as exc:
   assert str(exc)=="Upstream unavailable"

def test_live_request_size_and_backpressure(monkeypatch):
 from threading import BoundedSemaphore
 monkeypatch.setattr(app,"live_config",lambda:("https://capacity.example.test/v1/chat/completions","m","upstream","gateway"))
 slots=BoundedSemaphore(1)
 monkeypatch.setattr(app,"live_slots",slots)
 monkeypatch.setattr(app,"live_complete",lambda *args:"answer")
 live={**payload,"model":"live"}
 headers={"Authorization":"Bearer gateway"}
 assert slots.acquire(False)
 r=c.post("/v1/chat/completions",json=live,headers=headers)
 assert r.status_code==429 and r.headers["retry-after"]=="1"
 slots.release()
 big={**live,"messages":[{"role":"user","content":"é"*20000}]*3}
 assert c.post("/v1/chat/completions",json=big,headers=headers).status_code==413
 assert c.post("/v1/chat/completions",json=live,headers=headers).status_code==200
 assert slots.acquire(False)
 slots.release()

def test_opt_in_backup_only_when_primary_circuit_open(monkeypatch):
 primary=("https://primary.example.test/v1/chat/completions","primary","secret","gateway")
 backup=("https://backup.example.test/v1/chat/completions","backup","secret2","gateway")
 monkeypatch.setattr(app,"live_config",lambda:primary)
 monkeypatch.setattr(app,"backup_config",lambda:backup)
 calls=[]
 def call(messages,config):
  calls.append(config[1])
  if config==primary: raise RuntimeError("down")
  return "backup"
 monkeypatch.setattr(app,"live_complete",call)
 req={**payload,"model":"live-fallback"}
 headers={"Authorization":"Bearer gateway"}
 for _ in range(3): assert c.post("/v1/chat/completions",json=req,headers=headers).status_code==503
 assert calls==["primary"]*3
 r=c.post("/v1/chat/completions",json=req,headers=headers)
 assert r.status_code==200 and r.json()["model"]=="backup" and calls[-1]=="backup"
 assert c.post("/v1/chat/completions",json=req).status_code==401
 assert c.post("/v1/chat/completions",json={**req,"model":"live"},headers=headers).status_code==503

def test_stale_success_does_not_close_a_newly_opened_circuit():
    import app as module
    health={"identity":None,"failures":0,"open_until":0.0,"probe":False,"successes":0,"rejected":0,"generation":0}
    config=("https://example.com","model","key","gateway")
    slow=module.reserve_live(config,health)
    for _ in range(module.LIVE_FAILURE_THRESHOLD):
        reservation=module.reserve_live(config,health)
        module.finish_live(reservation,False,health)
    module.finish_live(slow,True,health)
    assert module.reserve_live(config,health) is None
    assert health["failures"]==module.LIVE_FAILURE_THRESHOLD


def test_backup_health_is_authenticated_and_independent(monkeypatch):
    import app as module
    config=("https://backup.test","backup","upstream-secret","gateway")
    monkeypatch.setattr(module,"backup_config",lambda:config)
    health={"identity":None,"failures":0,"open_until":0.0,"probe":False,"successes":0,"rejected":0,"generation":0}
    monkeypatch.setattr(module,"backup_health",health)
    assert c.get("/health/live/backup").status_code==401
    auth={"Authorization":"Bearer gateway"}
    assert c.get("/health/live/backup",headers=auth).json()["state"]=="closed"
    for _ in range(module.LIVE_FAILURE_THRESHOLD):
        module.finish_live(module.reserve_live(config,health),False,health)
    result=c.get("/health/live/backup",headers=auth).json()
    assert result["state"]=="open" and result["consecutive_failures"]==module.LIVE_FAILURE_THRESHOLD
    assert "upstream-secret" not in str(result)

