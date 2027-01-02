# Route
**Model gateway | MVP v0.1**

Route OpenAI-shaped non-streaming chat requests to configured models with fallback and counters.

## Run locally

```bash
python -m venv .venv
# Activate the environment for your OS.
pip install -r requirements.txt
uvicorn app:app --reload
```

Open http://127.0.0.1:8000/docs for an interactive API. Use `POST /v1/chat/completions` with the sample request in `example.json`.

```bash
python -m pytest -q
```

## Scope

Mock routes work without credentials. An opt-in HTTPS OpenAI-compatible upstream route is supported; streaming and production rate limiting are not implemented. Real provider connectivity has not been tested.

## Next milestones

- Add production-grade identity, observability and secure configuration where applicable.
- Add domain-specific integration and evaluation against representative data.
- Publish a reproducible end-to-end demo and measured results.

Built with Python and FastAPI. All examples use synthetic data.

### Opt-in live route

Set `ROUTE_UPSTREAM_URL` to the trusted provider's full HTTPS chat-completions endpoint, `ROUTE_UPSTREAM_MODEL` to its model name, `ROUTE_UPSTREAM_KEY` to the upstream token, and `ROUTE_GATEWAY_KEY` to a distinct gateway secret. Request model `live` with `Authorization: Bearer <gateway-secret>`. The server sends only the configured provider/model and does not follow redirects. Failures return a generic 503; no mock response is substituted. Mock routes remain unauthenticated and no external requests are made unless the live route is explicitly selected with valid authorization. Keep this demo local; do not expose it publicly without additional access controls and rate limiting. Tests use a mocked HTTP transport, not paid provider calls.

The live provider circuit opens after three consecutive failures, rejects further upstream calls for 30 seconds, then allows one recovery probe. Successful replies close the circuit. Authenticated `GET /health/live` reports process-local circuit state and counters without exposing the upstream URL or credentials. Mock routing is unaffected. This is a single-process safeguard, not distributed rate limiting or cross-provider failover.

Live-provider responses are read incrementally with a 1 MB decoded-body limit. Oversized, malformed, or empty completions fail closed rather than returning a simulated answer.

Authenticated live calls are capped at four concurrent upstream requests per process and 100 KB of UTF-8 message content per request. Saturated callers receive 429 with Retry-After; oversized input receives 413. Slots are released even on upstream errors.

Explicit `live-fallback` routes use a configured distinct HTTPS backup (`ROUTE_BACKUP_URL/MODEL/KEY`) only when the primary circuit is already open or probing. It has separate circuit state and shared concurrency limits and gateway authentication. A request already sent to a failing provider is never automatically replayed, avoiding uncertain double billing or side effects. No real provider is needed for tests.

`GET /health/live/backup` reports the independently configured backup circuit using the gateway bearer credential. It does not contact the upstream or disclose credentials.
