# OrderSense

An agentic ordering platform for a commissary kitchen: ordering staff build and place orders for delivery
locations on their routes, helped by an AI assistant. Placed orders are published to an event bus
(EventBridge; LocalStack locally).

Specs live in [`.kiro/specs`](.kiro/specs) and conventions in [`.kiro/steering`](.kiro/steering).

| Spec | Status |
|---|---|
| 01 Foundation and auth | ✅ done |
| 02 Catalog, ordering and events | next |
| 03 Ordering assistant | planned |
| 04 Agent observability and evals | planned |
| 05 Autonomous and multi-agent | planned |

## Run it

Requires Docker.

```bash
cp .env.example .env
docker compose up --build
```

| Service | URL |
|---|---|
| Frontend | http://localhost:8000 |
| Backend API | http://localhost:8080/api/v1 |
| API docs (OpenAPI) | http://localhost:8080/docs |
| Postgres | `localhost:5433` (user/password/db: `ordersense`) |
| LocalStack | http://localhost:4566 |

On start the backend waits for Postgres, runs `alembic upgrade head` and (with `SEED_ON_START=true`)
loads demo data. Backend and frontend reload when you edit files.

LocalStack is pinned to `4.14.0`, the last community image that runs without a `LOCALSTACK_AUTH_TOKEN`.

### Demo users (local only)

| Email | Password | Role | Routes |
|---|---|---|---|
| `admin@ordersense.local` | `admin-pass-123` | admin | all |
| `manager@ordersense.local` | `manager-pass-123` | manager | R-101, R-102 |
| `orderer@ordersense.local` | `orderer-pass-123` | orderer | R-101 |

The login page shows one-click buttons for these when `environment` in `frontend/public/config.json` is
`local`. Create more admins with:

```bash
docker compose exec backend python -m app.cli create-admin --email you@example.com --name "Your Name"
```

## Tests and checks

```bash
docker compose exec backend pytest            # unit + integration (uses the ordersense_test database)
docker compose exec backend ruff check .
docker compose exec frontend npm test
docker compose exec frontend npm run lint
```

Integration tests migrate `ordersense_test` once per run and roll back every test's transaction.

## Useful commands

```bash
docker compose exec backend alembic revision --autogenerate -m "msg"   # new migration
docker compose exec backend python -m app.cli seed                     # idempotent
docker compose down        # stop, keep data
docker compose down -v     # stop and reset the database
```

## How it fits together

- **Backend** (`backend/app`): FastAPI, layered `routers → services → crud → models`. Services own
  transactions and audit; CRUD applies route scope so a missing check in a router can't leak data.
  Every JSON response uses the envelope `{status, result, error?}` with stable error codes.
- **Auth**: bcrypt passwords, 15-minute JWT access tokens kept in memory in the browser, 7-day rotating
  refresh tokens in an httpOnly cookie, with reuse detection (a replayed token revokes its whole family)
  and login lockout (5 failures / 15 minutes).
- **Frontend** (`frontend/src`): React 19, MUI 9 (light/dark), Redux Toolkit, React Router 7. axios
  refreshes the access token once on 401 (shared by concurrent requests) and retries.
