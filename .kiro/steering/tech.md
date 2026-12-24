# Tech stack and conventions

## Stack

| Area | Choice | Notes |
|---|---|---|
| Backend | Python 3.12, FastAPI, Pydantic v2, pydantic-settings | One backend service (no microservices) |
| Database | PostgreSQL 16 with **pgvector** and **pg_trgm** | Docker image `pgvector/pgvector:pg16` |
| DB access | SQLAlchemy 2.x async + asyncpg | Writer and reader sessions (`DBSessionDep`, `ReadDBSessionDep`) |
| Migrations | **Alembic** (async template) | All schema changes, including extensions and indexes, go through Alembic |
| Auth | Email + password: bcrypt hashes, JWT access tokens (PyJWT), rotating refresh tokens in an httpOnly cookie | No external SSO |
| Event bus | Amazon EventBridge via boto3; **LocalStack** locally | Transactional outbox + publisher worker. LocalStack is pinned to `4.14.0`, the last community image that runs without an auth token (newer images need `LOCALSTACK_AUTH_TOKEN`) |
| AI | Pluggable providers in `app/agent/providers/` (registry + presets): OpenRouter (default), Gemini, Ollama, Groq, OpenAI or any OpenAI-compatible endpoint, chosen by `LLM_PROVIDER` | Everything outside `providers/` depends only on `LLMClient` / `EmbeddingClient` |
| Embeddings | Local **fastembed** `BAAI/bge-base-en-v1.5` (default) or `gemini-embedding-2`; 768 dimensions in pgvector | Embedding size is fixed by a migration; knowledge relevance cutoff is per model |
| Frontend | React 19, Vite 8, TypeScript 6.0, MUI 9, Redux Toolkit 2, React Router 7, axios, SCSS modules | Runtime `/config.json`; Inter font |
| Agent observability | OpenTelemetry (GenAI semantic conventions) → OTLP; optional local trace UI via the `observability` Compose profile; Prometheus metrics | Postgres stays the source of truth for turns |
| Streaming | Server-Sent Events from FastAPI; fetch-stream parser in the frontend | |
| Agent protocol | MCP (official Python SDK, Streamable HTTP) at `/mcp`, personal access tokens | Spec 05 |
| Local runtime | Docker Compose | `docker compose up --build` starts everything |
| Tests | pytest, pytest-asyncio, httpx; Vitest + React Testing Library | Integration tests use a separate test database |

## AI configuration

- Provider keys (`OPENROUTER_API_KEY`, `GEMINI_API_KEY`, ...): optional. Without it the app works fully, except the assistant (returns HTTP 503 `ASSISTANT_NOT_CONFIGURED`) and semantic search (falls back to trigram text search).
- `GEMINI_MODEL`: default `gemini-helium`, Google's recommended fast model for high-volume and agent/tool-use work. `GEMINI_EMBEDDING_MODEL`: default `gemini-embedding-2`.
- Model IDs change often. **Check the current list at https://ai.google.dev/gemini-api/docs/models before implementing** and keep every ID in config, never hard-coded.
- Use the SDK's Interactions API with `store=false`, so conversation history lives only in our Postgres, and send the history on each call. All SDK use stays inside `app/agent/llm.py` and `app/agent/embeddings.py`, so swapping the API style or provider touches only those files.

## Conventions

- **Layering:** `routers → services → crud → models`. Routers parse and validate input and call one service. Services hold business rules and transactions. CRUD functions only build and run queries. The assistant's tools call **services**, never CRUD or SQL directly.
- **Response envelope** for every JSON endpoint:
  ```json
  { "status": { "statusCode": 200, "statusMessage": "success" }, "result": {} }
  ```
  Errors use the same envelope plus `"error": {"code": "ORDER_CUTOFF_PASSED", "details": {...}}`, with a stable machine-readable `code`.
- **API paths** are versioned and plural: `/api/v1/orders`, `/api/v1/delivery-locations/{id}/menu`.
- **Money** is `Decimal` in Python and `NUMERIC(12,2)` in Postgres, never float. **Time** is stored as UTC `timestamptz`; business dates and cutoffs are computed in `BUSINESS_TIMEZONE` (default `America/New_York`).
- **IDs:** integer primary keys for reference data; UUIDs for orders, events, conversations and pending actions. Orders also get a readable `order_number` (`OS-2026-000123`).
- **Config** only comes from environment variables, loaded by `app/core/config.py` (pydantic-settings). No secrets in the repo; `.env.example` holds safe local defaults.
- **Logging:** loguru with JSON output. Every request gets an `X-Request-ID`, which is also copied into published events as `correlation_id`.
- **Python style:** ruff (lint + format), type hints everywhere, async all the way down.
- **Frontend style:** ESLint + Prettier. Components under `components/`, screens under `view/`, API calls only through `utils/axiosInstance.ts` and the URL builders in `config/config.tsx`.

## Common commands

```bash
cp .env.example .env
docker compose up --build                                   # whole stack
docker compose exec backend alembic upgrade head            # migrate (also runs on start)
docker compose exec backend alembic revision --autogenerate -m "msg"
docker compose exec backend python -m app.cli seed          # demo data (idempotent)
docker compose exec backend python -m app.cli embed-products
docker compose exec backend python -m app.cli ingest-knowledge
docker compose exec backend pytest
docker compose exec backend python -m evals run --mode replay --trials 1          # CI-style evals, no API key
docker compose exec backend python -m evals run --mode live --trials 3 --baseline evals/baselines/main.json
docker compose exec backend python -m app.cli replay-turn <turn_id>
docker compose --profile observability up                    # + local trace UI
docker compose exec frontend npm test
docker compose exec localstack awslocal sqs receive-message --queue-url http://localhost:4566/000000000000/ordersense-events-debug
```
