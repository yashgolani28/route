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
