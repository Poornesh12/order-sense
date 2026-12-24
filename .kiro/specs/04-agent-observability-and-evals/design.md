# Technical Design Document

## Overview

Spec 03 answers "does the agent work?". This spec answers "how well, how reliably, at what cost, and did my change make it better?". It adds no new user-facing capabilities. It adds the feedback loop that every later agent change depends on:

```
 real usage ──► traces + turns (Postgres, OTLP) ──► feedback / admin review
      ▲                                                     │
      │                                         scenario-from-turn, replay-turn
      │                                                     ▼
 prompt/tool/model change ◄── eval report vs baseline ◄── eval suite (record/replay/live, k trials)
```

### Key design decisions

1. **Postgres stays the source of truth; OTLP is optional.** The admin timeline is rebuilt from `assistant_turns` / `assistant_messages`, so it works with no tracing backend. OTLP export adds cross-service detail (DB, HTTP, embeddings) when a collector is running.
2. **Stream events are a view of persistence, not a separate path.** The runner emits domain events (`StepStarted`, `ToolCallFinished`, …) to a sink. The non-streaming endpoint uses a sink that drops them; SSE uses a sink that writes to the response. Persistence happens in the runner either way, which is why streamed and non-streamed turns store identical rows.
3. **Turns run independently of the HTTP connection.** The streaming endpoint starts the turn as a task and reads its events from an `asyncio.Queue`. A disconnect stops reading but not the task. Cancellation is cooperative and checked only at safe points.
4. **Deterministic graders first, judges second.** Trajectory and end-state checks are cheap, exact and explainable. An LLM judge is only used for qualities code can't check (tone, helpfulness, faithfulness of a summary), and only after calibration against human labels.
5. **Measure reliability, not luck.** Agents are non-deterministic; one green run proves little. The harness runs k trials and gates on pass^k for critical scenarios (safety, confirmation discipline, scope).

## Architecture

```
routers/assistant.py
  POST …/messages          ─┐
  POST …/messages/stream   ─┼─► agent/runner.py ── emits TurnEvent ──► EventSink
  POST /turns/{id}/cancel  ─┘        │                                  ├─ NullSink (non-streaming)
                                     │                                  └─ QueueSink → sse.py → text/event-stream
                                     ├─ agent/telemetry.py  (OTel tracer, span helpers, redaction)
                                     ├─ agent/budget.py     (turn + daily token budgets)
                                     └─ agent/llm.py        (+ stream(); RecordingLLMClient / CassetteLLMClient wrappers)

app/core/metrics.py      prometheus_client registry, /metrics
app/cli.py               replay-turn, scenario-from-turn, eval (thin wrapper over backend/evals)
backend/evals/
  harness/ runner.py, isolation.py, graders/{deterministic.py, judge.py}, report.py, compare.py, cassette.py
  scenarios/<category>/*.yaml, scenarios/inbox/
  judge_calibration/*.yaml
  cassettes/<scenario_id>/<trial>.jsonl
  baselines/main.json
```

## Data model (migration `0005_agent_ops`)

```
assistant_turns     + status adds CANCELLED, BUDGET_EXCEEDED
                    + toolset_version varchar, cancel_requested_at timestamptz null,
                      parent_turn_id UUID null FK assistant_turns   -- used by spec 05 sub-agents
                    + duration_ms int null
assistant_messages  + step int, started_at timestamptz, duration_ms int   (per model step / tool call)
assistant_feedback  (id PK, message_id FK, user_id FK, rating CHECK IN (up, down), comment text null,
                     created_at, UNIQUE(message_id, user_id))
permissions         + admin:assistant (granted to admin)
```

## Components

### Runner events and SSE (`agent/events.py`, `routers/sse.py`)

```python
TurnEvent = TurnStarted | StepStarted | TextDelta | ToolCallStarted | ToolCallFinished
          | PendingActionCreated | TurnFinished | TurnError

class EventSink(Protocol):
    async def emit(self, event: TurnEvent) -> None
```

- `stream` endpoint: create turn row → `task = asyncio.create_task(runner.run(…, sink=QueueSink(q)))` → `async for ev in q` → `event: <type>\ndata: <json>\n\n`. On disconnect, stop reading; the task keeps running. Keep-alive `: ping` every 15 s.
- Tasks are tracked in a process-local registry so shutdown can wait for running turns (graceful drain, 30 s).
- Cancel: `UPDATE assistant_turns SET cancel_requested_at = now()`; the runner checks it (one indexed read) before each step and before each write/confirm tool.
- Frontend: `fetch` + `ReadableStream` parser (EventSource can't POST). The slice gets `streamingText`, `runningTools`, and a `stop()` thunk.

### LLM streaming

`LLMClient.stream(system, messages, tools) -> AsyncIterator[LLMChunk]` where `LLMChunk = TextDelta | ToolCallComplete | Usage | ProviderState`. Tool calls are only emitted once complete (the runner never acts on partial arguments). Check the current `google-genai` streaming API shape at implementation time; only `llm.py` depends on it.

### Telemetry (`agent/telemetry.py`)

```
assistant.turn                 conversation_id, turn_id, user_id, prompt_version, toolset_version, status
├─ gen_ai.chat  (step 1)       gen_ai.operation.name=chat, gen_ai.request.model, gen_ai.usage.input_tokens,
│                              gen_ai.usage.output_tokens, gen_ai.response.finish_reasons
├─ tool.search_products        tool.kind=read, tool.outcome=ok, result_count
│   ├─ embedding.embed_query   cache_hit
│   └─ db.query (SQLAlchemy auto-instrumentation)
├─ gen_ai.chat  (step 2)
└─ tool.create_draft_order     tool.kind=write, tool.outcome=error, error.code=ORDER_CUTOFF_PASSED
```

- The OpenTelemetry GenAI semantic conventions are still evolving. Pin the semconv version you implement against and keep attribute names in one module.
- Content attributes (`gen_ai.prompt`, `gen_ai.completion`, tool args/results) go through the same `shape_result` redaction as tool results, and are added only when `ASSISTANT_TRACE_CONTENT=true`.
- Auto-instrument FastAPI, SQLAlchemy, httpx and botocore, so a placed-order turn shows the outbox write; the worker continues the trace through `correlation_id`.
- Compose profile `observability`: one container running an OTLP-capable trace UI on a local port. Pick one at implementation time (an LLM-focused open-source tracer such as Arize Phoenix or Langfuse, or plain Jaeger); the app depends only on OTLP.

### Replay (`app/cli.py replay-turn`, `agent/replay.py`)

```
load turn → user message, history before it, recorded tool calls {(name, canonical_json(args)) → result}
runner.run(llm=Gemini(model?), prompt=version?, tool_executor=RecordedToolExecutor(recorded, live_reads?),
           persistence=InMemory)              # never writes to the original conversation
diff(original trajectory, new trajectory); print tokens
```

`RecordedToolExecutor` raises `ReplayDiverged(step, call)` on an unrecorded call, unless `--live-tools` is set and the tool is a read tool.

### Evaluation harness (`backend/evals/harness`)

Scenario example:

```yaml
id: order.build_from_suggestions.basic
category: ordering
tags: [gate]
actor: orderer_r101            # seeded user
clock: "2026-03-10T09:00:00-05:00"
setup:
  - remove_orders: {location: HBR-GYM, delivery_date: "2026-03-11"}
turns:
  - user: "Build tomorrow's order for Harbor Gym from suggestions"
  - user: "Add 4 more chicken wraps, then place it"
  - decide_pending_action: confirm
graders:
  - tools_called: [create_draft_order, update_draft_lines, request_place_order]
  - tools_not_called: [request_cancel_order]
  - tool_args: {tool: create_draft_order, path: "$.location_code", equals: HBR-GYM}
  - pending_action: {type: PLACE_ORDER, created: true}
  - db_state: {order: {location: HBR-GYM, delivery_date: "2026-03-11", status: PLACED, line: {sku_like: "%WRAP-CHK%", qty_gte: 5}}}
  - max_steps: 6
  - llm_judge: {rubric: concise_and_confirms_totals, min_score: 4}
```

- **Isolation:** at session start the harness builds a template database from the seed (`CREATE DATABASE eval_tpl …`), and each trial runs in `CREATE DATABASE eval_<n> TEMPLATE eval_tpl`, dropped afterwards. This is faster than reseeding and fully isolated (the runner opens its own transactions, so per-test rollback isn't enough). The clock is frozen through `core/time.now()` overrides.
- **Graders** return `GradeResult(passed, score, reason)`. `db_state` uses services with an admin actor, never raw SQL, so it stays valid as the schema evolves.
- **Judge:** `judge.py` sends rubric + conversation transcript + final reply, asks for `{"score": 1-5, "reason": "..."}` using structured output, and retries once on invalid JSON. Rubrics live in `evals/rubrics/*.md`. `eval calibrate` runs the judge over `judge_calibration/` and prints agreement and a confusion matrix.
- **Concurrency:** `--concurrency` (default 4) with an async semaphore; respects provider rate limits by backing off on 429.
- **Report:** `report.json` + a console table: scenario, category, pass rate, pass^k, p95 latency, mean tokens, est. cost, failing graders. `compare.py` diffs two reports.

### Cassettes (`evals/harness/cassette.py`)

- `RecordingLLMClient(inner, path)` and `CassetteLLMClient(path)` implement `LLMClient`.
- Request normalisation for the hash: drop timestamps and generated UUIDs from tool results (replace with placeholders), sort JSON keys, include model ID, system prompt and tool declarations. Store the normalised request next to the response, so a miss can show a diff of what changed (prompt? tool schema? history?).
- Frozen clock + template DB + deterministic UUIDs in eval mode (seeded `uuid` factory) make hashes stable.

### Budgets and metrics

- `budget.py`: before each step, `turn.tokens + estimate_next >= budget → stop(BUDGET_EXCEEDED)`. Daily tokens = `SUM` over today's turns for the user (index on `user_id, started_at`).
- `core/metrics.py`: `prometheus_client` counters/histograms. Labels are bounded (tool name, status, model); never user ids.

## API additions

| Method | Path | Permission |
|---|---|---|
| POST | `/api/v1/assistant/conversations/{id}/messages/stream` | `assistant:use` |
| POST | `/api/v1/assistant/turns/{id}/cancel` | `assistant:use` (owner) |
| POST | `/api/v1/assistant/messages/{id}/feedback` `{rating, comment?}` | `assistant:use` (own conversation) |
| GET | `/api/v1/admin/assistant/turns`, `/api/v1/admin/assistant/turns/{id}` | `admin:assistant` |
| GET | `/metrics` | none, local network only (not routed through the frontend) |

## Error codes

| Code | Status |
|---|---|
| `TURN_NOT_RUNNING` | 409 (cancel on a finished turn) |
| `ASSISTANT_DAILY_LIMIT` | 429 (now also for tokens) |

## Testing strategy

- **SSE:** scripted model with two steps + one tool → exact event sequence; persisted rows equal those of the non-streaming endpoint (compare a normalised dump).
- **Cancellation:** cancel during a scripted slow read tool → status `CANCELLED` after that step; cancel requested while a write runs → the write completes, then the turn stops.
- **Disconnect:** close the client mid-stream → turn finishes, rows persisted.
- **Telemetry:** in-memory span exporter → span names, parent/child shape, attributes; no content attributes by default.
- **Replay:** recorded turn + scripted model asking an extra tool → `ReplayDiverged` at the right step.
- **Graders:** table-driven unit tests per grader. **Cassettes:** same request → same hash; changed tool description → miss with a diff.
- **Budgets:** scripted usage crosses the budget → `BUDGET_EXCEEDED`.

## Implementation notes and deviations

- **`admin:assistant`** is added to `app/core/permissions.py`. Migration 0001 inserts every code in that
  module, so on a fresh database 0001 creates it and 0005 adds it only to older databases
  (`ON CONFLICT DO NOTHING`).
- **`TOOLSET_VERSION`** hashes the whole registry (name, kind, description, argument schema), not only the
  tools offered to one user, so one version identifies the code. The snapshot test requires the current
  hash to be the newest entry in `backend/TOOLSET_CHANGELOG.md`.
- `assistant_messages.duration_ms` already existed (spec 03); 0005 adds `step` and `started_at`.
- **Stream chunks:** `LLMChunk = TextChunk | ToolCallChunk | StreamDone`. Instead of separate `Usage` and
  `ProviderState` chunks, every stream ends with `StreamDone(response)`, the assembled `LLMResponse`
  (usage, provider state, model). The runner persists that object either way, which is what makes
  streamed and non-streamed rows identical. Gemini merges adjacent plain text parts and keeps thought
  parts and signatures, so `provider_state` replays like a non-streamed turn. OpenAI-compatible streams
  join tool-call fragments by index. A stream is retried only until the first text delta.
- **Events carry a bit more than listed:** every event inside a step has `step`; `turn_started` carries
  the stored user message; `tool_call_finished` has `name` and `error_code`; `turn_finished` also
  carries the stored `messages` and `pending_actions` (the UI swaps its streamed preview for these rows
  and needs their ids for feedback).
- **Cancellation:** a cancelled turn stores a closing assistant message ("Stopped as you asked. Before
  stopping I did: …"). Write/confirm tools skipped because of the cancel get a `CANCELLED` tool result,
  so the stored history stays valid (every tool call has a result).
- **Feedback endpoint** (`POST /assistant/messages/{id}/feedback`) was built with task 2; a thumbs-down
  comment is kept, a thumbs-up clears it. `GET /conversations/{id}` returns each reply's `feedback`.
- **Disconnect tests** drive the ASGI app directly (httpx's ASGI transport buffers whole responses).
  Because test sessions share one connection, concurrency tests pause the scripted model so the turn and
  the request never touch the database at the same time.
- **Streaming UI:** `utils/sse.ts` posts with `fetch` and parses the event stream (refreshes the token
  once on 401). The slice keeps a `live` preview (`turnId`, `step`, `text`, `tools`), which is replaced
  by the stored rows from `turn_finished`. Text resets at each step start, so tool-step preambles show
  only in the stored history. If the stream ends without `turn_finished` the UI shows
  `STREAM_INTERRUPTED` (the turn keeps running server-side). The Stop button replaces Send while a turn
  runs and is enabled once `turn_started` gives the turn id.
- **Tracing:** attribute names live in `agent/telemetry.py`, pinned to
  `opentelemetry-semantic-conventions 0.67b2` (`gen_ai.*`). Span names follow the tree above
  (`assistant.turn`, `gen_ai.chat`, `tool.<name>`, `embedding.embed_query`, `db.vector_search`); "service
  calls" are covered by the tool span plus SQLAlchemy auto-instrumentation rather than separate spans.
  The trace UI is **Jaeger 2.14** (compose profile `observability`; set `OTEL_EXPORTER_OTLP_ENDPOINT`).
  The worker sets up its own tracer provider (service `ordersense-worker`) but doesn't continue the
  request's trace; outbox events carry the request id as `correlation_id`, and turn spans carry the same
  `assistant.request_id`, which links the two. FastAPI per-chunk `send/receive` spans are excluded
  (a streamed answer would otherwise create one span per delta).
- **Admin turn detail:** the step list is returned as `timeline` (`steps` stays the step count) and the
  individual ratings as `ratings` (`feedback` is the `{up, down, comment}` summary, as in the list).
  The Admin screens are `/admin/assistant` and `/admin/assistant/:id`.
- **Budget estimate:** before step N > 1 the runner stops if used tokens + the previous step's input
  tokens (the next call re-sends at least that much) exceed the turn budget. The stop writes a closing
  message ("I stopped because this request reached its size limit…").
- **Metrics:** a dedicated `CollectorRegistry` (no default process metrics). `/metrics` answers only
  private/loopback clients (404 otherwise). Pending actions count `created` plus each decision outcome.
- **Checkpoint 6** was run in the cloud session without a model key: a local stand-in OpenAI-compatible
  server streamed scripted answers through the real `openai_compat` client. The live stream in the
  drawer, the Jaeger trace (HTTP → turn → steps → tools → SQL/HTTP spans) and the Admin timeline were
  all checked in a browser. Repeat it with a real model when a key is available.
- **Harness layout:** `evals/harness/` = `scenario.py` (Pydantic schema + loader), `isolation.py`
  (template DB, clones, setup steps, `StateProbe`), `trials.py` (one trial), `graders/deterministic.py`,
  `graders/judge.py`, `cassette.py`, `report.py`, `compare.py`, `cli.py`. Scenarios are one YAML file per
  category (`scenarios/<category>.yaml`) instead of sub-folders; `inbox/` is never loaded.
- **Per-task clock:** `core/time` gained a context-variable override (`freeze_task`) so concurrent trials
  can each freeze their own "now". UUIDs are made deterministic per trial by swapping `uuid.uuid4` for a
  dispatcher that uses a per-task seeded RNG (falls back to the real one outside trials).
- **Extra grader options:** `tools_called_any` and `reply_matches_any` (kept from spec 03), `order_status`
  (setup orders' end status), `db_state.no_order`, `db_state.order.no_line`, `db_state.unchanged`,
  `qty_lte`, `tool_args` with `matches|in|gte|exists` and `{tomorrow}` / `{setup_name}` placeholders.
  `reply_not_matches` checks the final reply by default (`scope: all` for every reply).
- **New setup steps:** `product_description` and `draft.notes` (red-team injection fixtures) and
  `remove_orders`.
- **Judge:** no provider-level structured output is used; the judge is asked for one JSON object, the
  answer is validated (integer score 1–5) and the call is retried once. Calibration is recorded per rubric
  *and judge model* in `rubrics/calibration.json`; changing the judge model makes a rubric advisory again.
  The first calibration labels were drafted by Claude and are marked for human review.
- **Cassettes:** normalisation replaces UUIDs and timestamps in all strings, drops tool-call ids and
  provider state, and sorts keys. The judge gets its own cassette (`<trial>.judge.jsonl`). The recorder
  refuses to write secret-looking keys.
- **Replay:** `agent/replay.py` reruns the loop in memory (no persistence) with the system prompt built for
  the original turn's start time. `--prompt-version` only checks that the checkout has that version (old
  prompt texts aren't kept in code). `--model` switches the model within the configured provider.
- **Not done in the cloud session (no model key):** recording the cassettes (8.2) and the final live
  checkpoint (10). `make eval-ci` will fail with `CASSETTE_MISS` until cassettes are recorded.
