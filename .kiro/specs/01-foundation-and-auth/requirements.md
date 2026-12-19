# Requirements Document

## Introduction

This spec builds the base of OrderSense: the repository layout, the local Docker runtime, configuration, the PostgreSQL access layer with Alembic migrations, email/password authentication, role- and route-based authorization, user administration, demo seed data, API conventions, observability, the frontend shell with login, and the test setup.

Specs 02 (catalog, ordering and events) and 03 (ordering assistant) build on it. When this spec is complete, a developer can run `docker compose up --build`, sign in as a seeded user and land on an empty dashboard, and every later feature has a working pattern to follow.

## Glossary

- **Backend**: The single FastAPI application in `backend/app`
- **Frontend**: The React application in `frontend/`
- **Stack**: All containers started by `docker-compose.yml` (postgres, localstack, backend, worker, frontend)
- **Envelope**: The JSON response shape `{"status": {"statusCode", "statusMessage"}, "result"}`; errors add `"error": {"code", "details"}`
- **Access_Token**: A short-lived JWT sent as `Authorization: Bearer <token>`
- **Refresh_Token**: A long-lived random token in an httpOnly cookie, stored hashed in the database, used to get new Access_Tokens
- **Permission**: A string code that allows an action, e.g. `order:place`
- **Role**: A named set of Permissions (`orderer`, `manager`, `admin`)
- **Route_Scope**: The set of routes a user is assigned to; admins have all routes
- **Actor**: The authenticated user performing an action, plus the `source` (`ui`, `assistant`, `system`)

## Requirements

### Requirement 1: Repository layout and tooling

**User Story:** As a developer, I want a predictable project layout and tooling, so that I always know where code goes and how to check it.

#### Acceptance Criteria

1. THE repository SHALL follow the layout in `.kiro/steering/structure.md`, with `backend/`, `frontend/`, `docker/`, `docker-compose.yml`, `.env.example` and `README.md` at the root
2. THE Backend SHALL declare its dependencies and tool configuration (ruff, pytest) in `backend/pyproject.toml`, with pinned major versions
3. THE Frontend SHALL declare ESLint and Prettier configuration, and `npm run lint` SHALL pass on the initial code
4. THE repository SHALL include a `.gitignore` that excludes `.env`, `node_modules`, `__pycache__`, `.pytest_cache`, `dist` and coverage output
5. THE `README.md` SHALL explain how to start the Stack, the URLs of each service, the seeded users and how to run tests

### Requirement 2: Local runtime with Docker Compose

**User Story:** As a developer, I want to start the whole application with one command, so that I can work without installing Postgres, AWS or Python locally.

#### Acceptance Criteria

1. WHEN a developer runs `cp .env.example .env && docker compose up --build`, THE Stack SHALL start `postgres` (image `pgvector/pgvector:pg16`), `localstack`, `backend`, `worker` and `frontend`
2. THE `backend` container SHALL wait for Postgres to be healthy, run `alembic upgrade head`, and run the seed command when `SEED_ON_START=true`, before starting the API server
3. THE Stack SHALL expose the Frontend on `http://localhost:8000`, the Backend on `http://localhost:8080` (OpenAPI docs at `/docs`), Postgres on host port `5433` and LocalStack on `4566`
4. WHILE running under Docker Compose, THE Backend and Frontend SHALL reload automatically when source files change
5. THE `postgres` service SHALL keep its data in a named volume, so that `docker compose down` keeps data and `docker compose down -v` resets it
6. THE Stack SHALL define health checks for `postgres`, `localstack` and `backend`

### Requirement 3: Configuration

**User Story:** As a developer, I want all settings to come from environment variables with safe defaults, so that the same code runs locally and later in AWS.

#### Acceptance Criteria

1. THE Backend SHALL load all settings through a single pydantic-settings class in `app/core/config.py`
2. THE `.env.example` SHALL contain only safe local values and SHALL leave `GEMINI_API_KEY` empty
3. IF a required setting (`DATABASE_URL`, `JWT_SECRET`) is missing, THEN THE Backend SHALL fail at startup with an error that names the missing setting
4. IF `JWT_SECRET` is shorter than 32 characters AND `APP_ENV` is not `local` or `test`, THEN THE Backend SHALL refuse to start
5. WHERE `GEMINI_API_KEY` is empty, THE Backend SHALL start normally and report the assistant as not configured (see spec 03)
6. THE Frontend SHALL read its API base URL and environment name from `/config.json` at startup, so that one build works in every environment

### Requirement 4: Database access layer

**User Story:** As a developer, I want one consistent way to get a database session, so that every feature handles connections and transactions the same way.

#### Acceptance Criteria

1. THE Backend SHALL provide a `DatabaseSessionManager` for a writer engine and a reader engine, with a reader URL that falls back to the writer URL when `DATABASE_READ_URL` is empty
2. THE Backend SHALL expose FastAPI dependencies `DBSessionDep` (writer) and `ReadDBSessionDep` (reader)
3. THE engines SHALL set `application_name` (`ordersense-api`, `ordersense-api-reader`, `ordersense-worker`) so connections can be identified in `pg_stat_activity`
4. WHEN a service function changes data, THE service SHALL run its changes in one transaction that commits or rolls back as a whole
5. THE Backend SHALL dispose of its engines on shutdown

### Requirement 5: Schema migrations with Alembic

**User Story:** As a developer, I want every schema change to be a versioned migration, so that any database can be brought to the current schema reliably.

#### Acceptance Criteria

1. THE Backend SHALL use Alembic with the async template and a SQLAlchemy naming convention for indexes and constraints
2. THE first migration SHALL enable the `vector` and `pg_trgm` extensions and create the auth tables (`users`, `roles`, `permissions`, `role_permissions`, `routes` (stub), `user_route_access`, `refresh_tokens`)
3. THE migration that creates `roles`, `permissions` and `role_permissions` SHALL also insert the fixed reference data for the three roles and their Permissions
4. WHEN `alembic upgrade head` runs on an up-to-date database, THE command SHALL make no changes
5. WHEN `alembic downgrade base` runs, THE database SHALL return to an empty schema without errors
6. THE test suite SHALL include a check that `alembic revision --autogenerate` would detect no differences between the models and the migrated database

### Requirement 6: Authentication

**User Story:** As a user, I want to sign in with my email and password and stay signed in safely, so that only I can act on my orders.

#### Acceptance Criteria

1. WHEN a user posts a valid email and password to `POST /api/v1/auth/login`, THE Backend SHALL return an Access_Token (15 minutes) and the user profile, and set the Refresh_Token (7 days) as an httpOnly, SameSite=Lax cookie scoped to `/api/v1/auth`
2. THE Backend SHALL store passwords only as bcrypt hashes and Refresh_Tokens only as SHA-256 hashes
3. IF the email is unknown, the password is wrong or the user is inactive, THEN THE Backend SHALL return 401 with code `INVALID_CREDENTIALS`, without revealing which part was wrong
4. IF a user has 5 failed logins within 15 minutes, THEN THE Backend SHALL reject further logins for that email for 15 minutes with 429 and code `ACCOUNT_LOCKED`
5. WHEN `POST /api/v1/auth/refresh` is called with a valid Refresh_Token cookie, THE Backend SHALL issue a new Access_Token, rotate the Refresh_Token and revoke the old one
6. IF a revoked Refresh_Token is presented, THEN THE Backend SHALL revoke all of that user's Refresh_Tokens and return 401 (token reuse detection)
7. WHEN `POST /api/v1/auth/logout` is called, THE Backend SHALL revoke the current Refresh_Token and clear the cookie
8. WHEN `GET /api/v1/auth/me` is called with a valid Access_Token, THE Backend SHALL return the user's id, name, email, role, Permissions and Route_Scope
9. WHEN a user calls `POST /api/v1/auth/change-password` with the correct current password and a new password of at least 10 characters, THE Backend SHALL update the hash and revoke all other Refresh_Tokens
10. IF a protected endpoint is called without a valid, unexpired Access_Token, THEN THE Backend SHALL return 401 with code `UNAUTHENTICATED`

### Requirement 7: Authorization

**User Story:** As an admin, I want users to see and do only what their role and routes allow, so that data and actions stay controlled.

#### Acceptance Criteria

1. THE Backend SHALL define these Permissions: `catalog:view`, `order:view`, `order:edit`, `order:place`, `order:cancel`, `insights:view`, `assistant:use`, `admin:users`, `admin:knowledge`, `admin:events`
2. THE role `orderer` SHALL have `catalog:view`, `order:view`, `order:edit`, `order:place`, `order:cancel` and `assistant:use`; `manager` SHALL also have `insights:view`; `admin` SHALL have all Permissions
3. THE Backend SHALL provide a dependency `require_permission("<code>")`; IF the user lacks the Permission, THEN THE Backend SHALL return 403 with code `FORBIDDEN`
4. WHILE a non-admin user reads or changes route-scoped data, THE Backend SHALL include only routes in the user's Route_Scope
5. IF a user requests a single route-scoped record outside their Route_Scope, THEN THE Backend SHALL return 404 (not 403), so that IDs cannot be probed
6. THE Backend SHALL resolve Permissions and Route_Scope on each request from the database, so that role changes apply at the next request

### Requirement 8: User administration

**User Story:** As an admin, I want to manage users, their roles and their routes, so that new staff can start and leavers lose access.

#### Acceptance Criteria

1. WHERE a user has `admin:users`, THE Backend SHALL provide `GET/POST /api/v1/admin/users`, `GET/PATCH /api/v1/admin/users/{id}` and `PUT /api/v1/admin/users/{id}/routes`
2. WHEN an admin creates a user, THE Backend SHALL require email, full name, role and an initial password, and SHALL reject duplicate emails (case-insensitive) with 409 `EMAIL_EXISTS`
3. WHEN an admin deactivates a user, THE Backend SHALL revoke all of that user's Refresh_Tokens
4. IF an admin tries to deactivate themselves or remove their own admin role, THEN THE Backend SHALL reject it with 400 `CANNOT_MODIFY_SELF`
5. WHEN an admin changes a user, THE Backend SHALL write an audit entry with the admin, the change and the time

### Requirement 9: Seed data

**User Story:** As a developer, I want realistic demo data loaded with one command, so that every feature can be tried immediately.

#### Acceptance Criteria

1. THE Backend SHALL provide `python -m app.cli seed`, which loads demo data from `backend/seed/*.json`
2. WHEN the seed command runs more than once, THE result SHALL be the same as running it once (idempotent upserts by natural keys)
3. THE seed data SHALL include three users (`admin@ordersense.local`, `manager@ordersense.local`, `orderer@ordersense.local`) with documented local-only passwords, and route assignments for the non-admins
4. THE Backend SHALL provide `python -m app.cli create-admin --email ... --name ...`, which prompts for a password and does not echo it
5. THE seed command SHALL refuse to run WHEN `APP_ENV` is `prod`

### Requirement 10: API conventions and errors

**User Story:** As a frontend or assistant developer, I want every endpoint to behave the same way, so that clients can handle responses and errors generically.

#### Acceptance Criteria

1. THE Backend SHALL serve all endpoints under `/api/v1` and return JSON in the Envelope
2. THE Backend SHALL map errors to the Envelope with a stable `error.code`: validation errors → 400 `VALIDATION_ERROR` with field details; domain errors → their own status and code; unhandled errors → 500 `INTERNAL_ERROR` with no internal details
3. THE Backend SHALL return list endpoints as `{"items": [...], "total": n, "page": p, "page_size": s}`, with `page_size` capped at 100
4. THE Backend SHALL allow CORS only from the origins in `CORS_ORIGINS`, with credentials enabled
5. THE Backend SHALL publish an OpenAPI schema at `/openapi.json` and interactive docs at `/docs`

### Requirement 11: Observability

**User Story:** As a developer, I want structured logs and health endpoints, so that I can debug problems and check readiness.

#### Acceptance Criteria

1. THE Backend SHALL log in JSON with timestamp, level, message, request id, user id (when known) and route
2. WHEN a request arrives without an `X-Request-ID` header, THE Backend SHALL generate one; it SHALL return the id in the response header and include it in every log line for that request
3. THE Backend SHALL NOT log passwords, tokens, cookies or the `Authorization` header
4. THE Backend SHALL provide `GET /api/v1/health/live` (process is up) and `GET /api/v1/health/ready` (database reachable, migrations at head, plus the status of the event bus and the assistant configuration)

### Requirement 12: Frontend shell and login

**User Story:** As a user, I want a login page and an app layout that shows only what I can use, so that the app feels simple and safe.

#### Acceptance Criteria

1. THE Frontend SHALL use React 19, Vite, TypeScript, MUI 9, Redux Toolkit, React Router 7, axios and SCSS modules, with the folder layout in `structure.md`
2. WHEN a user submits the login form, THE Frontend SHALL call the login endpoint, keep the Access_Token in memory (Redux, not localStorage) and go to the dashboard
3. WHEN the app loads, THE Frontend SHALL try `POST /auth/refresh` once to restore the session from the cookie
4. WHEN an API call returns 401, THE Frontend SHALL try one refresh and retry the request once; IF the refresh fails, THEN it SHALL return the user to the login page with a "session expired" message
5. THE Frontend SHALL show navigation items and actions only when the user has the matching Permission
6. THE Frontend SHALL provide the app layout (header with user menu and logout, side navigation, content area) and a 404 page
7. THE Frontend SHALL let users change their password and let admins manage users (list, create, edit role/routes, deactivate)

### Requirement 13: Testing foundation

**User Story:** As a developer, I want tests that are fast to run and trustworthy, so that changes can be made with confidence.

#### Acceptance Criteria

1. THE Backend SHALL run unit tests with no database or network, and integration tests against a separate database `ordersense_test` that is migrated at the start of the test session
2. WHEN integration tests run, EACH test SHALL run inside a transaction that is rolled back, so that tests do not affect each other
3. THE Backend test suite SHALL cover login, refresh rotation, reuse detection, lockout, permission checks, Route_Scope filtering, user administration and the migration round trip
4. THE Frontend SHALL have Vitest + React Testing Library tests for the login flow, the refresh-on-401 behaviour and permission-based navigation
5. THE commands `docker compose exec backend pytest` and `docker compose exec frontend npm test` SHALL run the suites
