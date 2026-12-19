# Technical Design Document

## Overview

This design covers the parts every later feature depends on: the Docker runtime, configuration, the database layer and Alembic, authentication, authorization, user administration, seed data, API conventions and the frontend shell. Stack and conventions are in `.kiro/steering/tech.md`; folder layout is in `.kiro/steering/structure.md`.

### Key design decisions

1. **One backend, clear layers.** A single FastAPI app (no microservices), organised as `routers → services → crud → models`. Spec 03's assistant tools call the same services as the routers, so business rules live in one place.
2. **Own authentication.** Email/password with bcrypt, short JWT access tokens and rotating refresh tokens. The access token stays in memory in the browser (not localStorage), which limits damage from XSS; the refresh token is an httpOnly cookie the browser JavaScript can't read.
3. **Two-level authorization.** Permissions (what you may do) and route scope (which data you may see). Route scope is applied inside CRUD queries, so a missing check in a router can't leak data.
4. **Alembic owns the schema.** Extensions (`vector`, `pg_trgm`), tables, indexes and reference data (roles/permissions) all come from migrations. Demo data comes from the seed command, not migrations.
5. **Writer/reader sessions** (as in the boilerplate), even though locally both point at the same database, so read-heavy endpoints can move to a replica later without code changes.

## Architecture

```
                 ┌────────────────────────── docker compose ─────────────────────────────┐
Browser ──────►  │ frontend (Vite :8000) ──► backend (FastAPI :8080) ──► postgres (:5433→5432)│
                 │                              │                          ▲            │
                 │                              │ outbox rows              │            │
                 │                         worker (outbox publisher) ──────┘            │
                 │                              └──► localstack (EventBridge, SQS :4566)  │
                 └────────────────────────────────────────────────────────────────────────┘
```

`worker` and `localstack` are used from spec 02 onwards; this spec only defines and starts them (the worker runs a no-op loop until spec 02 adds the publisher).

### Docker Compose services

| Service | Image / build | Ports | Notes |
|---|---|---|---|
| `postgres` | `pgvector/pgvector:pg16` | `5433:5432` | Volume `pgdata`; healthcheck `pg_isready`; init script creates `ordersense_test` |
| `localstack` | `localstack/localstack:4.14.0` | `4566` | `SERVICES=events,sqs`; init scripts in `docker/localstack/init/ready.d/` |
| `backend` | `backend/Dockerfile` | `8080:8080` | Entrypoint `docker-entrypoint.sh`: wait for db → `alembic upgrade head` → optional seed → `uvicorn app.main:app --reload` |
| `worker` | same image as backend | – | Command `python -m app.events.worker` |
| `frontend` | `frontend/Dockerfile` | `8000:8000` | `vite --host 0.0.0.0 --port 8000`; anonymous volume for `node_modules` |

`docker/postgres/init/01-test-db.sql` creates the `ordersense_test` database (extensions are created by Alembic in each database).

### Configuration (`app/core/config.py`)

| Setting | Default (local) | Purpose |
|---|---|---|
| `APP_ENV` | `local` | `local`, `test`, `dev`, `prod` |
| `DATABASE_URL` | `postgresql+asyncpg://ordersense:ordersense@postgres:5432/ordersense` | Writer |
| `DATABASE_READ_URL` | empty → writer | Reader |
| `JWT_SECRET` | local-only value in `.env.example` | HS256 signing key |
| `ACCESS_TOKEN_TTL_MIN` / `REFRESH_TOKEN_TTL_DAYS` | `15` / `7` | |
| `CORS_ORIGINS` | `http://localhost:8000` | Comma-separated |
| `BUSINESS_TIMEZONE` | `America/New_York` | Used by spec 02 |
| `SEED_ON_START` | `true` (local only) | |
| `LOG_LEVEL` | `INFO` | |
| `AWS_ENDPOINT_URL`, `AWS_REGION`, `EVENT_BUS_NAME` | `http://localstack:4566`, `us-east-1`, `ordersense-events` | Used by spec 02 |
| `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_EMBEDDING_MODEL` | empty, `gemini-helium`, `gemini-embedding-2` | Used by spec 03 |

`Settings` is created once (`get_settings()` with `lru_cache`) and validated at import time; validation errors list the missing fields.

## Components and interfaces

### Database layer (`app/core/database.py`)

```python
class DatabaseSessionManager:
    def __init__(self, url: str, application_name: str, **engine_kwargs): ...
    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]: ...   # rollback on error, always close
    async def close(self) -> None: ...

writer = DatabaseSessionManager(settings.database_url, "ordersense-api")
reader = DatabaseSessionManager(settings.database_read_url or settings.database_url, "ordersense-api-reader")

async def get_db_session(): ...          # yields writer session
async def get_read_db_session(): ...     # yields reader session
DBSessionDep = Annotated[AsyncSession, Depends(get_db_session)]
ReadDBSessionDep = Annotated[AsyncSession, Depends(get_read_db_session)]
```

- `async_sessionmaker(expire_on_commit=False)`, so objects stay usable after a service commits.
- Pool: `pool_size=5, max_overflow=10, pool_pre_ping=True, pool_recycle=1800`.
- Services own the transaction with `async with session.begin():`. CRUD functions never commit.

### Responses and errors (`app/core/responses.py`, `app/core/exceptions.py`)

```python
def ok(result=None, status_code=200, message="success") -> JSONResponse
def paginated(items, total, page, page_size) -> dict    # becomes "result"

class AppError(Exception):
    status_code: int = 400
    code: str = "BAD_REQUEST"
    def __init__(self, message: str, details: dict | None = None): ...

class NotFoundError(AppError):      status_code, code = 404, "NOT_FOUND"
class ForbiddenError(AppError):     status_code, code = 403, "FORBIDDEN"
class UnauthenticatedError(AppError): status_code, code = 401, "UNAUTHENTICATED"
class ConflictError(AppError):      status_code, code = 409, "CONFLICT"
```

Handlers are registered in `create_app()`: `AppError` → its status/code; `RequestValidationError` → 400 `VALIDATION_ERROR` with `details.fields = [{"loc", "msg"}]`; `HTTPException` → its status; `Exception` → 500 `INTERNAL_ERROR` (logged with stack trace, body stays generic). Domain errors in later specs subclass `AppError` (e.g. `CutoffPassedError`, code `ORDER_CUTOFF_PASSED`).

### Security (`app/core/security.py`)

- `hash_password` / `verify_password`: `bcrypt` (cost 12). Verification takes about the same time when the user doesn't exist (verify against a dummy hash), so the response time doesn't reveal which emails exist.
- `create_access_token(user_id, role)`: HS256 JWT with `sub`, `role`, `iat`, `exp`, `jti`, `type="access"`.
- `decode_access_token(token)`: checks signature, `exp` and `type`; raises `UnauthenticatedError`.
- Refresh tokens: `secrets.token_urlsafe(48)`; stored as `sha256(token)` with `user_id`, `family_id`, `expires_at`, `revoked_at`, `replaced_by_id`, `user_agent`, `ip`.

**Refresh rotation and reuse detection:**
1. Look up the token hash. Not found or expired → 401.
2. Already revoked → **reuse detected**: revoke every token in the same `family_id` → 401.
3. Otherwise revoke it, create a new token in the same family, return a new access token and set the new cookie.

**Login lockout:** table `login_attempts(email_lower, attempted_at, success)`. Five failures in the last 15 minutes → 429 `ACCOUNT_LOCKED`. A successful login doesn't clear history; the lock just expires with the window.

### Current user and permissions (`app/core/dependencies.py`)

```python
@dataclass(frozen=True)
class CurrentUser:
    id: int
    email: str
    full_name: str
    role: str
    permissions: frozenset[str]
    route_ids: frozenset[int] | None     # None = all routes (admin)

    def can(self, permission: str) -> bool: ...

async def get_current_user(request, db: ReadDBSessionDep) -> CurrentUser   # decodes token, loads role/permissions/routes, checks is_active
CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]

def require_permission(code: str): ...   # returns a dependency that raises ForbiddenError

# crud/scope.py
def scope_to_routes(stmt, actor: CurrentUser, route_column): ...   # adds WHERE route_id IN (...) unless admin
```

Permissions and routes are loaded on each request (one query with joins), so role changes apply immediately (Req 7.6). Later specs can cache this if needed.

### Audit (`app/services/audit.py`)

`record(session, actor, action, entity_type, entity_id, details: dict, source)` inserts into `audit_events` inside the caller's transaction. Spec 01 uses it for user administration; spec 02 adds order actions and spec 03 assistant actions.

## Data models (migration `0001_foundation`)

```
users                (id PK, email CITEXT-like unique on lower(email), full_name, password_hash,
                      role_id FK roles, is_active bool, created_at, updated_at, last_login_at)
roles                (id PK, code unique: orderer|manager|admin, name)
permissions          (id PK, code unique, description)
role_permissions     (role_id FK, permission_id FK, PK(role_id, permission_id))
routes               (id PK, code unique e.g. R-101, name, is_active)        -- created here, filled by spec 02 seed
user_route_access    (user_id FK, route_id FK, PK(user_id, route_id))
refresh_tokens       (id UUID PK, user_id FK, family_id UUID, token_hash unique, expires_at,
                      revoked_at null, replaced_by_id null, created_at, user_agent, ip)
login_attempts       (id PK, email_lower, attempted_at, success bool) + index(email_lower, attempted_at)
audit_events         (id PK, actor_user_id FK null, source, action, entity_type, entity_id,
                      details JSONB, request_id, created_at) + index(entity_type, entity_id)
```

- `CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS pg_trgm;` run first.
- Unique index `ux_users_email_lower ON users (lower(email))`.
- Reference rows for `roles`, `permissions`, `role_permissions` are inserted with `op.bulk_insert` in the same migration (Req 5.3) and deleted in `downgrade()`.
- `alembic/env.py` imports `app.models` so autogenerate sees every model, and uses `compare_type=True`.
- Naming convention: `ix_%(column_0_label)s`, `uq_%(table_name)s_%(column_0_name)s`, `fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s`, `pk_%(table_name)s`, `ck_%(table_name)s_%(constraint_name)s`.

## API

| Method | Path | Permission | Notes |
|---|---|---|---|
| POST | `/api/v1/auth/login` | public | `{email, password}` → `{access_token, expires_in, user}` + cookie |
| POST | `/api/v1/auth/refresh` | cookie | → `{access_token, expires_in}` + rotated cookie |
| POST | `/api/v1/auth/logout` | cookie | Clears cookie |
| GET | `/api/v1/auth/me` | authenticated | `{id, email, full_name, role, permissions[], routes[]}` |
| POST | `/api/v1/auth/change-password` | authenticated | `{current_password, new_password}` |
| GET | `/api/v1/admin/users` | `admin:users` | Paginated, filter `q`, `role`, `is_active` |
| POST | `/api/v1/admin/users` | `admin:users` | |
| GET / PATCH | `/api/v1/admin/users/{id}` | `admin:users` | PATCH: `full_name`, `role`, `is_active`, `password` |
| PUT | `/api/v1/admin/users/{id}/routes` | `admin:users` | `{route_ids: []}` (replaces) |
| GET | `/api/v1/routes` | `catalog:view` | Scoped list (full catalog in spec 02) |
| GET | `/api/v1/health/live`, `/api/v1/health/ready` | public | |

## Frontend design

```
src/
  view/index.tsx                 providers: Router, Theme, Redux; loads config.json first
  view/app/App.tsx               routes; <ProtectedRoute permission=...>
  view/app/Header.tsx            user menu: change password, logout
  view/app/Sidenav.tsx           items filtered by permissions
  view/LoginComponent/           email/password form, error states (invalid, locked)
  view/Dashboard/                placeholder (filled by spec 02)
  view/Admin/Users/              list, create/edit dialog, route assignment
  view/Account/ChangePassword/
  view/PageNotFound/
  redux/reducer/authSlice.ts     { accessToken, user, status }  (not persisted)
  utils/axiosInstance.ts         baseURL from config; Authorization header; on 401 → single-flight refresh → retry once
  config/config.tsx              loadConfig(); URL builders, e.g. config.urls.authLogin()
```

- **Single-flight refresh:** if several requests get 401 at once, they share one refresh promise.
- `withCredentials: true` on axios, so the refresh cookie is sent.
- The visual style follows the boilerplate theme: MUI, primary `#a5cf4f`, secondary `#003349`.

## Error handling

| Situation | Status | Code |
|---|---|---|
| Bad / missing token | 401 | `UNAUTHENTICATED` |
| Wrong credentials / inactive user | 401 | `INVALID_CREDENTIALS` |
| Locked out | 429 | `ACCOUNT_LOCKED` |
| Missing permission | 403 | `FORBIDDEN` |
| Record outside route scope / missing | 404 | `NOT_FOUND` |
| Duplicate email | 409 | `EMAIL_EXISTS` |
| Self-modification | 400 | `CANNOT_MODIFY_SELF` |
| Validation | 400 | `VALIDATION_ERROR` |

## Testing strategy

- **Unit** (`tests/unit`): security helpers (hash, JWT encode/decode/expiry), `CurrentUser.can`, `scope_to_routes` (compile SQL and check the `IN` clause), error handlers, config validation.
- **Integration** (`tests/integration`):
  - Session fixture: migrate `ordersense_test` to head once.
  - Each test runs in a connection-level transaction with SAVEPOINTs, rolled back at the end.
  - `httpx.AsyncClient(transport=ASGITransport(app))` with dependency overrides that bind sessions to that connection.
  - Covers every acceptance criterion in Requirements 6–8, plus the migration round trip (`upgrade head` → `downgrade base` → `upgrade head`) and the autogenerate "no diff" check (Req 5.6), using `alembic.autogenerate.compare_metadata`.
- **Frontend**: Vitest + RTL with MSW for API mocks: login success and failure, refresh-on-401 retry, logout, nav filtering by permissions.
