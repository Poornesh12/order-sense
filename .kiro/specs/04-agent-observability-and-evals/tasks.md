# Implementation Plan: Agent Observability and Evals

## Overview

Make the spec 03 agent measurable: turn events and streaming → tracing → admin timeline → budgets/metrics → eval harness v2 → cassettes → replay and feedback. Paths are relative to the repository root.

**Rules for every task**
- Specs 01–03 must be complete.
- No unit/integration test calls the Gemini API. Only `backend/evals` in `live`/`record` mode does.
- Run `pytest` (and `npm test` for UI tasks) after every task.

## Tasks

- [x] 1. Data model and versioning
  - [x] 1.1 Migration `0005_agent_ops` (turn statuses, `toolset_version`, `cancel_requested_at`, `parent_turn_id`, per-message step timing, `assistant_feedback`, `admin:assistant` permission)
    - _Requirements: 1.6, 6.2, 8.1_
  - [x] 1.2 `TOOLSET_VERSION` hash + snapshot test + `TOOLSET_CHANGELOG.md`
    - _Requirements: 8.1, 8.2_

- [x] 2. Turn events and streaming
  - [x] 2.1 `agent/events.py` (`TurnEvent` types, `EventSink`, `NullSink`, `QueueSink`); runner emits events at every point
    - _Requirements: 1.2, 1.4_
  - [x] 2.2 `LLMClient.stream()` for Gemini and `ScriptedLLMClient` (chunked script); runner uses streaming when a sink wants text deltas
    - _Requirements: 1.3_
  - [x] 2.3 SSE endpoint, background task registry, graceful drain, keep-alive, disconnect handling
    - _Requirements: 1.1, 1.5, 1.7_
  - [x] 2.4 Cancellation endpoint + cooperative checks (before steps and write tools)
    - _Requirements: 1.6_
  - [x] 2.5 Tests: event order, streamed == non-streamed persistence, disconnect, cancellation points
    - _Requirements: 9.1_

- [x] 3. Streaming UI
  - [x] 3.1 Fetch-stream parser, slice state (`streamingText`, `runningTools`), Stop button, live tool chips
    - _Requirements: 1.8_
  - [x] 3.2 Feedback buttons + comment dialog
    - _Requirements: 6.1, 6.2_
  - [x] 3.3 Frontend tests (stream rendering, stop, feedback)

- [x] 4. Tracing
  - [x] 4.1 `agent/telemetry.py`: tracer setup (no-op without endpoint), span helpers, GenAI attributes, redaction, auto-instrumentation (FastAPI, SQLAlchemy, httpx, botocore)
    - _Requirements: 2.1, 2.2, 2.3, 2.5_
  - [x] 4.2 Compose `observability` profile with a local OTLP trace UI; README section
    - _Requirements: 2.4_
  - [x] 4.3 Admin turns API (list + timeline rebuilt from Postgres) and Admin → Assistant Turns screen with feedback filter
    - _Requirements: 2.6, 2.7, 6.3_
  - [x] 4.4 Tests with in-memory exporter (shape, attributes, redaction)
    - _Requirements: 9.1_

- [x] 5. Budgets and metrics
  - [x] 5.1 Turn token budget + daily token limit; status endpoint shows token usage
    - _Requirements: 7.1, 7.2, 7.3, 7.5_
  - [x] 5.2 `/metrics` with bounded labels
    - _Requirements: 7.4_
  - [x] 5.3 Tests
    - _Requirements: 9.1_

- [x] 6. Checkpoint (done with a local stand-in model in the cloud session; repeat with a real model): start with `--profile observability`; send a message that searches products and creates a draft; see the live stream in the drawer, the trace (with DB spans) in the trace UI, and the same timeline in Admin → Assistant Turns.

- [x] 7. Evaluation harness v2
  - [x] 7.1 Scenario schema (Pydantic) + loader; template-database isolation; frozen clock; deterministic UUIDs in eval mode
    - _Requirements: 4.1, 4.5_
  - [x] 7.2 Deterministic graders with table-driven tests
    - _Requirements: 4.2, 9.1_
  - [x] 7.3 Trials, concurrency, metrics (pass@k, pass^k, latency, tokens, cost), JSON + console report, baseline compare, exit codes
    - _Requirements: 4.6, 4.7, 4.10_
  - [x] 7.4 LLM judge + rubrics + calibration set (≥20 labelled replies) + `eval calibrate`
    - _Requirements: 4.3, 4.4_
  - [x] 7.5 Port the spec 03 scenarios to the new format and grow the suite to ≥40 across all categories, including ≥10 red-team scenarios (add the needed injected product description / order note fixtures)
    - _Requirements: 4.8, 4.9_

- [ ] 8. Cassettes and CI
  - [x] 8.1 `RecordingLLMClient`, `CassetteLLMClient`, request normalisation, miss diff
    - _Requirements: 5.1, 5.2, 5.3_
  - [ ] 8.2 Record cassettes for the whole suite; `make eval-ci` (replay, 1 trial); CI job
    - Done: `make eval-ci`, `make eval-record`. Open: recording needs a model key and quota (not available in
      the cloud session); there is no CI pipeline in the repo yet, so `make eval-ci` is the entry point.
    - _Requirements: 5.4, 5.5_

- [x] 9. Replay and feedback loop
  - [x] 9.1 `replay-turn` with `RecordedToolExecutor`, `--live-tools` (reads only), trajectory diff
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5_
  - [x] 9.2 `scenario-from-turn` writing skeletons to `scenarios/inbox/`
    - _Requirements: 6.4_
  - [x] 9.3 Tests (divergence detection, no writes to the original conversation)
    - _Requirements: 9.1_

- [ ] 10. Final checkpoint
  - Run the live suite with `--trials 5`, save `baselines/main.json`, and record pass^k per category, cost per run and `PROMPT_VERSION`/`TOOLSET_VERSION` in the README
  - Make one deliberate prompt change, run the suite against the baseline, and write down what the comparison showed (this is the workflow every later agent change follows)
  - _Requirements: 4.7, 4.10_
  - Open: needs a live model (quota). See docs/HANDOFF.md.
