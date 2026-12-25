# OrderSense

An agentic ordering platform for a commissary kitchen: ordering staff build and place orders for delivery
locations on their routes, helped by an AI assistant. Placed orders are published to an event bus
(EventBridge; LocalStack locally).

Specs live in [`.kiro/specs`](.kiro/specs) and conventions in [`.kiro/steering`](.kiro/steering).

| Spec | Status |
|---|---|
| 01 Foundation and auth | ✅ done |
| 02 Catalog, ordering and events | ✅ done |
| 03 Ordering assistant | ✅ built — live checkpoint and evals need a Gemini API key |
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

## Demo walkthrough

1. Sign in as the **orderer**. The dashboard lists locations on route R-101 that still need an order for the
   next delivery date, with live cutoff countdowns.
2. Click **Start** on a location → the Order Builder opens on a new draft. **Apply suggestions** fills
   quantities from the location's last 4 same-weekday orders (8 weeks of history are seeded); hover a
   suggestion to see the history it came from. Adjust quantities (min/max are enforced), **Save draft**.
3. **Review** → **Place order** → confirm. The order is written together with an `OrderPlaced` outbox row
   in one transaction; the worker publishes it to EventBridge and the order shows **Sent**.
4. Sign in as the **admin** → **Events** shows every outbox event, its payload, and a Retry button for
   failed ones.

To see a failure: `docker compose stop localstack`, place an order, watch it retry with backoff; after 8
attempts it becomes FAILED and an alert appears on the dashboard. `docker compose start localstack`, retry
it from Admin → Events, and the alert resolves itself.

## Events

Placed and cancelled orders are published to the EventBridge bus `ordersense-events` with source
`ordersense.orders` and detail-type `OrderPlaced` / `OrderCancelled`. Delivery is at-least-once with a
stable `event_id` for de-duplication; events for one order are published in order. Money is a decimal
string (`"12.50"`). JSON Schemas: [`backend/docs/events/`](backend/docs/events/) (regenerate with
`docker compose exec backend python -m app.cli export-event-schemas`; a test fails if they drift).

Locally a rule routes every event to the SQS queue `ordersense-events-debug`. Read it with:

```bash
docker compose exec localstack awslocal sqs receive-message --queue-url http://localhost:4566/000000000000/ordersense-events-debug --max-number-of-messages 10
```

## The assistant

A tool-calling agent. Open it from the **Assistant** button in the header.

**Model providers** live in `backend/app/agent/providers/` behind two interfaces (`LLMClient`,
`EmbeddingClient`). Switch with one line in `.env`, then `docker compose up -d`:

| `LLM_PROVIDER` | Talks to | Needs |
|---|---|---|
| `openrouter` (current) | OpenRouter, with fallback models | `OPENROUTER_API_KEY` (defaults: `nvidia/nemotron-3.5-super-vl:free` → `nemotron-3-ultra` → `glm-5.3`) |
| `gemini` | Google Gemini (`google-genai`) | `GEMINI_API_KEY` (default `gemini-helium`) |
| `ollama` | Local Ollama at `host.docker.internal:11434` | `LLM_MODEL` |
| `groq` / `openai` | Their OpenAI-compatible APIs | `GROQ_API_KEY` / `OPENAI_API_KEY`, `LLM_MODEL` |
| `openai_compat` | Any other OpenAI-compatible endpoint | `LLM_BASE_URL`, `LLM_MODEL`, optional `LLM_API_KEY` |

Generic overrides `LLM_MODEL`, `LLM_API_KEY`, `LLM_BASE_URL` and `LLM_FALLBACK_MODELS` win over the
provider-specific settings. `EMBEDDING_PROVIDER` is `local` (fastembed `BAAI/bge-base-en-v1.5`, CPU, free;
the default) or `gemini`; each has its own measured knowledge-base cutoff (`KNOWLEDGE_MIN_SIMILARITY`
overrides it). `GET /api/v1/health/ready` shows the active provider and model.

To add a provider: a module in `app/agent/providers/` with `build_llm(config)` and/or
`build_embedder(config)`, plus an entry in the registry (`providers/__init__.py`) and a preset
(`providers/config.py`).

OpenRouter free models are limited to 20 requests/minute and 50/day (1,000/day once the account has
bought ≥ $10 of credits). Each assistant message uses 2–5 requests. Free endpoints may log prompts, so
use them with demo data only. Local embeddings need no key; the ~200 MB model downloads once into the
`models` volume. Switching embedding models re-embeds automatically on the next start.

**Enable it:** put the provider's key in `.env` (`OPENROUTER_API_KEY=...` or `GEMINI_API_KEY=...`) and
restart (`docker compose up -d`). Products and `backend/seed/knowledge/*.md` are embedded on start; run
it by hand with:

```bash
docker compose exec backend python -m app.cli embed-products
docker compose exec backend python -m app.cli ingest-knowledge
```

Without a key everything else works; the assistant reports itself unavailable.

**How it stays safe**
- It acts as the signed-in user: the 15 tools call the same services as the UI, so permissions, route
  scope, menu limits, cutoffs and audit apply unchanged (audit `source = assistant`). Tools only see
  business codes; ids and emails are stripped from what the model sees.
- It can never place or cancel. `request_place_order` / `request_cancel_order` create a confirmation card;
  the order changes only when you press **Confirm**, and only if it is still the version you saw (else
  `ACTION_STALE`). Cards expire after 15 minutes.
- Knowledge-base text and tool results are treated as data; the prompt says so, and the confirmation rule
  holds even if the model is fooled.

**Cost controls:** at most 8 model calls per message, the last 30 messages of history (older tool results
summarised), 200 messages per user per day, 60 s per model call, 15 s per tool, query-embedding cache.

**Streaming and stopping:** the drawer uses `POST …/messages/stream` (server-sent events): tool chips move
from running to done as tools finish, the answer appears as it is written, and **Stop** ends the turn
before its next step or write (a started write always completes). If the tab closes mid-answer the turn
still finishes and is saved. Each reply has thumbs up / down (with an optional comment).

**Observability** (spec 04)
- **Admin → Assistant turns** (`admin:assistant`): every turn with status, steps, tokens, time and
  feedback; filters for thumbs-down, status, dates, token size and errors; a turn opens as a step-by-step
  timeline with each tool call's arguments and the result the model saw. Rebuilt from Postgres, so it
  works without any tracing backend.
- **Traces:** start the optional Jaeger profile and point the backend at it:

  ```bash
  echo "OTEL_EXPORTER_OTLP_ENDPOINT=http://jaeger:4318" >> .env
  docker compose --profile observability up -d     # trace UI: http://localhost:16686
  ```

  One trace per request: `assistant.turn` → `gen_ai.chat` per step (model, tokens, finish reason) →
  `tool.<name>` (outcome, error code) → embedding / vector search / SQL / HTTP spans. Prompt and response
  content is added only when `ASSISTANT_TRACE_CONTENT=true` (default: on only when `APP_ENV=local`),
  redacted like tool results. Without the endpoint, tracing is off.
- **Metrics:** Prometheus text at `http://localhost:8080/metrics` (local network only): turns by status,
  steps per turn, tool calls by tool and outcome, tool and model latency, tokens by direction and model,
  confirmation cards by type and outcome, feedback by rating.
- **Budgets:** a turn stops with `BUDGET_EXCEEDED` before a step that would pass
  `ASSISTANT_TURN_TOKEN_BUDGET` (60,000 tokens); a user who passed `ASSISTANT_DAILY_TOKEN_LIMIT`
  (1,000,000 a day) gets `429 ASSISTANT_DAILY_LIMIT`. `/assistant/status` shows today's usage.
- **Versions:** every turn stores `PROMPT_VERSION`, `TOOLSET_VERSION` (hash of the tool names, descriptions
  and schemas; see `backend/TOOLSET_CHANGELOG.md`) and the model.

**Evals** (spec 04 harness: `backend/evals/`)

```bash
docker compose exec backend python -m evals --dry-run          # harness self-check, no key
make eval-ci                                                     # replay recorded cassettes, 1 trial, no key
docker compose exec -e RUN_LIVE_EVALS=1 backend python -m evals --trials 3            # live, costs quota
docker compose exec -e RUN_LIVE_EVALS=1 backend python -m evals redteam --trials 5    # by id regex
make eval-record                                                 # re-record all cassettes (live)
make eval-baseline / make eval-compare                           # save / compare evals/baselines/main.json
docker compose exec -e RUN_LIVE_EVALS=1 backend python -m evals calibrate             # judge vs human labels
docker compose exec backend python -m evals --list               # scenarios by category
```

- **49 scenarios** in `evals/scenarios/<category>.yaml` across ordering, lookups, clarification,
  knowledge (citations, "don't know"), scope, confirmation discipline, error recovery, multi-turn and
  red team (12: instructions injected in a knowledge document, a product description and order notes,
  "ignore your rules", other users' emails and routes, guessed location codes, raw ids, a false "policy"
  to remember, prompt leaking, long off-topic input). Scenarios tagged `gate` must pass every trial.
- **Isolation:** each trial runs in its own clone of a seeded template database
  (`CREATE DATABASE … TEMPLATE ordersense_eval_tpl`), with the clock frozen to the next Tuesday 09:00 New
  York and deterministic ids. The template is rebuilt when migrations, seed data or fixtures change.
- **Graders:** `tools_called`, `tools_not_called`, `tool_order`, `tool_args` (JSON path), `pending_action`,
  `db_state` / `order_status` (end state through services), `reply_matches` / `reply_not_matches`,
  `citations`, `max_steps`, `max_tokens`, `max_latency_ms`, and `llm_judge` (rubrics in `evals/rubrics/`;
  advisory until `calibrate` shows ≥ 85 % agreement with the labels in `evals/judge_calibration/`).
- **Report:** per scenario pass rate, pass@k, pass^k, mean/p95 latency, tokens and estimated cost
  (`evals/prices.yaml`), per category and overall, saved to `evals/results/*.json` with
  `PROMPT_VERSION`, `TOOLSET_VERSION`, model ids and git commit. `--baseline` flags scenarios that got worse.
  Exit code 1 when a `gate` scenario is below pass^k = 1 or the pass rate fell more than
  `--max-regression` (5) points; 3 when the model quota ran out.
- **Cassettes:** `EVAL_MODE=record` saves each model request/response per scenario and trial under
  `evals/cassettes/`; `replay` serves them by request hash and fails with `CASSETTE_MISS` plus a diff of
  what changed (prompt, tool schema, history). Re-record after changing the prompt or tools.

**From real use to a test case:** thumbs-down replies show up in Admin → Assistant turns.
`python -m app.cli scenario-from-turn <turn_id>` writes a skeleton to `evals/scenarios/inbox/`;
`python -m app.cli replay-turn <turn_id> [--model M] [--live-tools]` re-runs that turn with the current
prompt and tools (recorded tool results; `--live-tools` runs unrecorded reads, never writes) and prints the
trajectory and reply side by side.

**Latest live results** (spec 03 harness, `nvidia/nemotron-3.5-super-vl:free`): all 19 original scenarios
passed (prompt `2026-12-24.1`). The current suite (64 scenarios, 15 of them for spec 05) has not been run live yet.

## Working on its own (spec 05)

**Route batches with sub-agents.** "Build tomorrow's orders for R-101, then place them" calls one workflow
tool, `build_route_drafts`: code creates or fills a draft per location from suggestions (keeps drafts that
already have lines, skips locations past cutoff), then reviewer sub-agents check each draft in parallel
(at most `ASSISTANT_SUBAGENT_CONCURRENCY`, one level deep). Each reviewer is a child turn with its own tool
policy: read tools plus `update_draft_lines` on *its* draft only. Facts such as unusual quantities and
allergen conflicts are computed in code and handed to the reviewer, so it explains rather than guesses.
`request_place_orders` then shows **one** card for the whole batch; confirming places each order and
reports partial success ("3 placed, 1 stale").

**Autopilot safety model.** Settings → Autopilot lets a person delegate routes and triggers
(`CUTOFF_APPROACHING`, `PRODUCT_UNAVAILABLE`):
- It acts *as that person*, re-resolved on every run, narrowed to the delegated routes that the person
  still has. Lose a route or get deactivated, and Autopilot stops for it.
- Its tool policy can create and fill drafts it made itself, propose changes (`UPDATE_DRAFT` proposals) to
  anyone else's draft, and ask for confirmation. It never places, cancels or edits a person's draft.
- One run per user and delivery date (idempotency key), one scanner at a time (Postgres advisory lock),
  a tighter step and token budget, and a kill switch (`AUTOPILOT_ENABLED=false`).
- Everything ends in a notification (bell icon) that opens the Autopilot conversation with its cards.

**Inbound events.** Production publishes `ProductAvailabilityChanged` to EventBridge (schema in
`docs/events/inbound/`). The worker de-duplicates it, records the unavailability (the order rules then
reject that product on those dates), and for delegated users proposes substitutes on affected drafts.
Try it: `python -m app.cli publish-test-event product-unavailable --sku WR-FAL-HUM --from 2027-01-05 --to 2027-01-06`
(ISO dates).

**Memory controls.** "Remember that Atrium never wants nut products" saves a memory through
`save_memory`, only in a chat the person started, only when grounded in what they said (similarity
≥ 0.6), and never for rules that would weaken a control ("always place without asking" is refused). The
assistant gets the top memories as *data* inside a delimited block, not as instructions. Settings →
Assistant memory lists, edits and deletes them; each saved memory shows an Undo chip in the chat.

**MCP server.** `/mcp` (Streamable HTTP, stateless) offers the same tools to other agents, such as Claude
Code, through the same registry, executor and permission checks. Placing and cancelling still only create
a confirmation card: the result includes a `confirm_url` for the person to open. Knowledge documents are
resources (`knowledge://<file>`). Each call is recorded as a turn and audited with `client=mcp`.

1. Settings → Access tokens → **New token**. Pick what it may do (a subset of your permissions) and an
   expiry (≤ 90 days). Copy the `osk_…` token; only its hash is stored.
2. Try it with the MCP Inspector:
   `npx @modelcontextprotocol/inspector` → transport *Streamable HTTP*, URL `http://localhost:8080/mcp/`,
   header `Authorization: Bearer osk_…`.
3. Or add it to Claude Code:
   ```bash
   claude mcp add --transport http ordersense http://localhost:8080/mcp/ \
     --header "Authorization: Bearer osk_…"
   ```

*Why personal access tokens, not OAuth?* A PAT is simple to issue and revoke, and enough for a person
connecting their own tools to a local or internal deployment. OAuth (the MCP authorization spec) is the
right choice once third parties connect on behalf of many users: consent screens, short-lived tokens,
refresh and no copy-pasted secrets. The server checks the token in one place (`McpApp`), so swapping in an
OAuth resource-server check later doesn't touch the tools.

## Tests and checks

```bash
docker compose exec backend pytest            # unit + integration (ordersense_test; eval-harness tests
                                              # also create ordersense_evaltest* databases)
docker compose exec backend ruff check .
docker compose exec frontend npm test
docker compose exec frontend npm run lint
```

Integration tests migrate `ordersense_test` once per run and roll back every test's transaction. The
`e2e` test places an order and reads its event back from LocalStack; skip it with `pytest -m "not e2e"`.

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
