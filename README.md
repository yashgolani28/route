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

Mock providers only; no live LLM, streaming, auth, or production rate limiting.

## Next milestones

- Add production-grade identity, observability and secure configuration where applicable.
- Add domain-specific integration and evaluation against representative data.
- Publish a reproducible end-to-end demo and measured results.

Built with Python and FastAPI. All examples use synthetic data.
