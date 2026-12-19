# Implementation Plan: Foundation and Auth

## Overview

Build the base of OrderSense from the bottom up: runtime and config, database and migrations, auth, authorization, admin, seed data, then the frontend shell. Paths are relative to the repository root.

**Rules for every task**
- Follow `.kiro/steering/*.md` (stack, layering, envelope, naming).
- Every schema change is an Alembic revision in the same task.
- Run `docker compose exec backend pytest` (and `npm test` for frontend tasks) after each task; it must pass before the next task starts.
- Pin library versions when adding them, and check the current stable versions at that time.

## Tasks

- [x] 1. Repository and runtime skeleton
  - [x] 1.1 Create the repository layout
    - Folders from `structure.md`; root `.gitignore`, `README.md` (stub), `.env.example`
    - `backend/pyproject.toml` with FastAPI, uvicorn, pydantic-settings, SQLAlchemy[asyncio], asyncpg, alembic, pgvector, bcrypt, PyJWT, loguru, boto3, google-genai; dev: pytest, pytest-asyncio, httpx, ruff
    - _Requirements: 1.1, 1.2, 1.4_
  - [x] 1.2 Docker Compose stack
    - `docker-compose.yml` with `postgres`, `localstack`, `backend`, `worker`, `frontend`, health checks and the `pgdata` volume
    - `docker/postgres/init/01-test-db.sql` creates `ordersense_test`
    - `backend/Dockerfile` + `docker-entrypoint.sh` (wait for db → alembic upgrade → optional seed → uvicorn --reload)
    - `worker` runs `python -m app.events.worker` (no-op loop with a log line for now)
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 2.6_
  - [x] 1.3 Configuration
    - `app/core/config.py` `Settings` with every setting in design.md; startup validation; JWT secret length rule
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5_
  - [x] 1.4 App factory, envelope, errors, logging
    - `app/main.py` `create_app()`; `core/responses.py`; `core/exceptions.py` and its handlers; CORS
    - Request-id middleware and JSON logging with redaction of secrets
    - Health endpoints (`ready` checks the db and the Alembic head; event bus / assistant shown as `not_checked` until specs 02/03)
    - _Requirements: 10.1, 10.2, 10.4, 10.5, 11.1, 11.2, 11.3, 11.4_

- [x] 2. Database and migrations
  - [x] 2.1 Database layer
    - `core/database.py`: `DatabaseSessionManager`, writer/reader, `DBSessionDep`, `ReadDBSessionDep`, `application_name`; dispose on shutdown
    - Services own transactions (`async with session.begin()`); add a test that a failing service rolls back all its changes
    - _Requirements: 4.1, 4.2, 4.3, 4.4, 4.5_
  - [x] 2.2 Alembic setup and first migration
    - `alembic init -t async`, naming convention, `env.py` reading `DATABASE_URL` and importing `app.models`
    - Models + migration `0001_foundation`: extensions, auth tables, `routes` stub, `audit_events`, `login_attempts`; roles/permissions reference data
    - _Requirements: 5.1, 5.2, 5.3, 7.1, 7.2_
  - [x] 2.3 Test harness
    - `tests/conftest.py`: migrate `ordersense_test`, per-test transaction rollback, `client` fixture, factory helpers (`make_user(role, routes)`)
    - Tests: migration round trip, autogenerate no-diff, `upgrade head` is a no-op the second time
    - _Requirements: 5.4, 5.5, 5.6, 13.1, 13.2, 13.5_

- [x] 3. Checkpoint: `docker compose up --build` starts all services; `/api/v1/health/ready` is green; tests pass.

- [x] 4. Authentication
  - [x] 4.1 Security helpers
    - `core/security.py`: bcrypt hashing with constant-time path for unknown users, JWT create/decode, refresh token generation and hashing
    - Unit tests
    - _Requirements: 6.2, 6.10_
  - [x] 4.2 Login, lockout, me
    - `services/auth.py`, `crud/users.py`, `routers/auth.py`: login (sets cookie), lockout via `login_attempts`, `/me`
    - _Requirements: 6.1, 6.3, 6.4, 6.8_
  - [x] 4.3 Refresh rotation, reuse detection, logout, change password
    - _Requirements: 6.5, 6.6, 6.7, 6.9_
  - [x] 4.4 Integration tests for every criterion in Requirement 6
    - _Requirements: 13.3_

- [x] 5. Authorization
  - [x] 5.1 `CurrentUser`, `get_current_user`, `require_permission`, `crud/scope.py::scope_to_routes`
    - _Requirements: 7.3, 7.4, 7.5, 7.6_
  - [x] 5.2 `GET /api/v1/routes` (scoped, paginated list shape) as the first scoped endpoint; tests for orderer (own routes), admin (all), unknown/foreign id → 404
    - _Requirements: 7.4, 7.5, 10.3, 13.3_

- [x] 6. User administration and audit
  - [x] 6.1 `services/audit.py`
    - _Requirements: 8.5_
  - [x] 6.2 Admin user endpoints: list/create/get/patch/routes; duplicate email, deactivate revokes tokens, self-modification guard; audit entries
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5_
  - [x] 6.3 Integration tests
    - _Requirements: 13.3_

- [x] 7. Seed data and CLI
  - [x] 7.1 `app/cli.py` with `seed` and `create-admin`; `backend/seed/users.json`, `routes.json`
    - Idempotent upserts; refuses in `prod`; documented local passwords
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5_
  - [x] 7.2 Test: running `seed` twice gives the same row counts
    - _Requirements: 9.2_

- [x] 8. Checkpoint: log in via `/docs` with each seeded user; `/auth/me` shows the right permissions and routes.

- [x] 9. Frontend shell
  - [x] 9.1 Vite + React + TS + MUI + Redux + Router project, ESLint/Prettier, theme, `config/config.tsx` loading `/config.json`, `public/config.json`, `Dockerfile`
    - _Requirements: 1.3, 3.6, 12.1_
  - [x] 9.2 `authSlice`, `axiosInstance` with bearer header, `withCredentials` and single-flight refresh-on-401
    - _Requirements: 12.2, 12.3, 12.4_
  - [x] 9.3 Login page, app layout (header, permission-filtered side nav), dashboard placeholder, 404, change password
    - _Requirements: 12.2, 12.5, 12.6, 12.7_
  - [x] 9.4 Admin → Users screens (list, create/edit, route assignment, deactivate)
    - _Requirements: 12.7_
  - [x] 9.5 Vitest + RTL + MSW tests: login, refresh-on-401, logout, nav filtering
    - _Requirements: 13.4, 13.5_

- [x] 10. Final checkpoint
  - Fresh clone → `cp .env.example .env && docker compose up --build` → sign in as each seeded user in the browser
  - Fill in `README.md` (services, URLs, users, commands, tests)
  - _Requirements: 1.5, 2.1_
