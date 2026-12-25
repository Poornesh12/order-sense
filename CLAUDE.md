# OrderSense — notes for Claude

Agentic ordering platform for a commissary kitchen, built spec by spec as a project for learning agentic
engineering. **Read `docs/HANDOFF.md` first** for current status, decisions and next steps. Specs are in
`.kiro/specs/0N-*/{requirements,design,tasks}.md`; conventions are in `.kiro/steering/*.md`.

## Working agreement (from the user)
- One spec at a time, on its own branch stacked on the previous one (`spec-0N-...`). Tick tasks in the
  spec's `tasks.md` as they're done; record deviations in the spec's `design.md`.
- **Ask before committing; push only when asked.** Commit messages end with the Co-Authored-By line.
- Never print, commit or log secrets. `.env` is git-ignored and holds the user's API keys
  (`OPENROUTER_API_KEY`, `GEMINI_API_KEY`). You may add new keys to `.env`, but don't change their values.
- Verify UI changes in the browser pane, not just with tests. The user cares that the UI looks polished.

## Run / test (everything runs in Docker)
```bash
docker compose up -d                       # postgres, localstack, backend :8080, worker, frontend :8000
docker compose exec backend pytest -q      # ~277 tests, uses ordersense_test DB, never calls real models
docker compose exec backend ruff check . && docker compose exec backend ruff format --check .
docker compose exec frontend npm test      # Vitest + RTL + MSW
docker compose exec frontend npm run lint  # eslint + prettier check
docker compose exec backend python -m evals --dry-run          # eval harness check, no key needed
docker compose exec -e RUN_LIVE_EVALS=1 backend python -m evals 'regex' --trials 3   # real model, costs quota
make eval-ci                               # replay recorded cassettes (no key); make eval-record re-records
```
Demo logins: `orderer@` / `manager@` / `admin@ordersense.local`, passwords `orderer-pass-123` etc.

## Gotchas that have already cost time
- **Host npm is broken** (npm 11.5 arborist crash). Install frontend packages with
  `docker run --rm -v "$PWD/frontend":/app -w /app node:22-alpine npm install <pkg>`, then
  `docker compose up -d --build --renew-anon-volumes frontend`. Host `node_modules` has Linux binaries,
  so run Vite and Vitest in the container. `npx tsc -b --noEmit` and `npx eslint .` work on the host.
- **Async SQLAlchemy:** never touch an unloaded relationship (MissingGreenlet). Initialise new collections
  (`chunks=[]`) and `await db.refresh(obj)` before serialising server-generated columns.
- **Services own transactions** via `core.database.transaction(session)`. Never hold a transaction across
  a model call.
- **Tests:** all sessions share one connection with savepoints, so read sessions *commit* on close (see
  `tests/integration/conftest.py`) and agent tests serialise sessions with a lock (`agent_fixtures.py`).
  If you edit an already-applied migration, rebuild the test DB:
  `DATABASE_URL=$TEST_DATABASE_URL alembic downgrade base && ... upgrade head` inside the backend container.
- **Clock:** use `app.core.time.now()/today()` (tests freeze them); JWT expiry also uses that clock.
  Outbox and message ordering use the DB's `clock_timestamp()`.
- **Frontend lint (React compiler rules):** no `setState` synchronously in effects and no `Date.now()`
  during render. Use `hooks/useApi` (derived loading), `hooks/useNow`, and re-mount with `key` to reset
  form state. MUI 9: style overrides per colour go in `variants`; `theme.vars` may be undefined in types.
- **Free model quotas:** OpenRouter free models allow 50 requests/day (1,000/day after buying ≥ $10 of
  credits). One assistant message = 2–7 requests. Gemini free `gemini-helium` = 20/day. Check before
  running evals; the harness fails fast with `ASSISTANT_QUOTA_EXHAUSTED` when the cap is hit.
- LocalStack is pinned to `4.14.0` (newer images need an auth token).
- Ruff line length is 110; `RUF001/2` (typographic characters) are allowed on purpose.
- Changing a tool's description/schema changes `TOOLSET_VERSION`: add the new hash to
  `backend/TOOLSET_CHANGELOG.md` (a unit test enforces it), bump `PROMPT_VERSION` for prompt edits, and
  re-record cassettes.
- pytest's `norecursedirs = ["evals"]` also skips any test folder named `evals`; eval-harness tests live
  in `tests/unit/eval_harness/` and `tests/integration/test_eval_harness.py`.
- **Cloud sessions (no Docker images from ghcr.io, no HuggingFace):** run Postgres 16 natively
  (`apt-get install postgresql-16-pgvector`, `pg_ctlcluster 16 main start`, create role/DBs `ordersense`,
  `ordersense_test`), a Python 3.12 venv with `uv pip install` of the backend deps, LocalStack via
  `dockerd &` + `docker compose up -d localstack`, and `npm ci` in `frontend/`. Point `DATABASE_URL` /
  `TEST_DATABASE_URL` at `localhost:5432`. The fastembed model can't download there; use fake embeddings.

## Map
- `backend/app`: `routers → services → crud → models`; `agent/` (providers/, search, rag, runner,
  subagents, reviewer, workflows/, autopilot/, memory, prompts, tools/ incl. policy.py); `mcp/` (MCP
  server at /mcp, PAT auth). Model providers: `agent/providers/` (types, config presets, gemini,
  openai_compat, local embeddings, fakes for tests); switch with `LLM_PROVIDER` / `EMBEDDING_PROVIDER`;
  `events/` (contracts, outbox, publisher, worker, inbound/); `core/` (config, db, security, time).
- `backend/evals`: live eval harness + `scenarios/*.yaml`. `backend/seed`: demo data and knowledge docs.
- `frontend/src/view`: screens; `redux/reducer/{auth,assistant}Slice.ts`; `utils/axiosInstance.ts`.
