# Handoff — OrderSense (as of 2026-12-25)

This document lets a new session (Claude or a person) continue without the previous conversation.
`CLAUDE.md` has the working rules and gotchas; this file has the state, decisions and next steps.

## 1. What this project is
OrderSense: staff order fresh food from a commissary for delivery locations on their routes. Placed
orders go out as events on Amazon EventBridge (LocalStack locally) through a transactional outbox. An
AI assistant (tool-calling agent) can look things up, build and edit drafts, and answer policy
questions, but placing or cancelling always needs the user to press **Confirm**.
The user's goal is to **learn agentic engineering** by building it spec by spec.

Remote: https://github.com/Poornesh12/order-sense (push only when the user asks).

## 2. Status

| Spec | Branch (stacked) | State |
|---|---|---|
| 01 Foundation & auth | `main` @ `3b99bf7` | ✅ done, pushed |
| 02 Catalog, ordering & events | `spec-02-catalog-ordering` @ `cd26062` | ✅ done, pushed |
| 03 Ordering assistant | `spec-03-ordering-assistant` | ✅ done (all 19 evals passed live on prompt 2026-12-24.1 / 2026-12-20.1); several commits not pushed |
| 04 Agent observability & evals | `spec-04-agent-observability-77cwsw` @ `a05c2c9` | ✅ tasks 1–7, 8.1, 9 done, pushed; 8.2 (record cassettes) and 10 (live baseline) need a model key |
| 05 Autonomous & multi-agent | `spec-05-autonomous-multi-agent` | ✅ tasks 1–10 done (cloud session 2026-12-25); 11 (replay + live `--trials 5` run) needs a model key. Pushed only if the user asked |

Nothing is merged into `main` beyond spec 01. Merging the stacked branches (PRs 02 → main, then 03) is
the user's call.

Tests at handoff: backend 277 passed, frontend 34 passed, ruff/eslint/prettier/tsc clean. Eval suite: 64
scenarios (15 for spec 05); dry run works end to end.

## 3. Immediate next steps
1. **Spec 04 leftovers (need a model key, run on the Mac):**
   - Record cassettes: `make eval-record` (49 scenarios × 1 trial ≈ 150–250 model requests, so more than
     one day of the free OpenRouter cap; run by category regex over several days, e.g.
     `python -m evals redteam --mode record --trials 1`). Commit `backend/evals/cassettes/`. Then
     `make eval-ci` must pass with no key.
   - Final checkpoint (task 10): `make eval-baseline` (5 trials), record pass^k per category, cost and
     PROMPT_VERSION/TOOLSET_VERSION in the README; then make one deliberate prompt change and
     `make eval-compare`.
   - Calibrate the judge: review the labels in `backend/evals/judge_calibration/` (drafted by Claude), then
     `python -m evals calibrate`.
   - Repeat checkpoint 6 with a real model: `docker compose --profile observability up -d` with
     `OTEL_EXPORTER_OTLP_ENDPOINT=http://jaeger:4318` in `.env`.
2. Spec 03/04 branches: push / open PRs when the user asks. The spec 04 branch was committed in a cloud
   session whose GitHub push was refused (app not connected); check the remote branch is up to date.
3. **Spec 05 leftovers (need a model key):** the 15 new scenarios need cassettes too (include them in
   `make eval-record`); the final checkpoint wants a live `--trials 5` run in the README with orchestrator
   vs sub-agent token cost (the report prints both). Try the MCP server with Claude Code (README →
   "Working on its own"). After pulling, rebuild the backend image (new dependency `mcp`) and run
   migrations (0006).
4. Optional: a local model through Ollama for unlimited free evals (see section 5).

## 4. Environment / config
- `.env` (git-ignored) currently has `LLM_PROVIDER=openrouter`, a valid `OPENROUTER_API_KEY` (free
  tier, no credits), `OPENROUTER_MODEL=nvidia/nemotron-3.5-super-vl:free`, fallbacks
  `nvidia/nemotron-3-ultra-550b-a55b:free,z-ai/glm-5.3:free`, `EMBEDDING_PROVIDER=local`, and a
  `GEMINI_API_KEY` (free tier, 20 req/day for `gemini-helium`).
- Embeddings: fastembed `BAAI/bge-base-en-v1.5` (768d) in the backend; model cached in the `models`
  volume; products and knowledge were re-embedded with it. Knowledge cutoff 0.68 (measured).
- Databases: `ordersense` (dev, contains the user's own UI orders plus demo orders OS-2026-000497
  (Lexington, placed by the assistant) and OS-2026-000516 (Harbor Gym Sat 26 Dec, placed by the
  assistant)), `ordersense_test` (pytest), `ordersense_eval` (evals, created by the harness).
- The containers may be stopped; `docker compose up -d` starts everything (migrations and seeding run on
  start).

## 5. Decisions and deviations (why things are the way they are)
- Current library majors instead of the original spec's: React 19, MUI 9, React Router 7, Vite 8,
  TS 6.0 (typescript-eslint doesn't support TS 7 yet), SQLAlchemy 2.1, FastAPI 0.168.
- LocalStack pinned 4.14.0 (later images require an auth token).
- Spec 01: refresh-token reuse detection has a 10 s grace window (two tabs refreshing at once is not
  theft). JWT `exp` is checked against the app clock.
- Spec 02: the menu grid is a plain MUI table (no DataGrid). Event JSON Schemas are in
  `backend/docs/events/` (a test fails if they drift; regenerate with `python -m app.cli
  export-event-schemas`). Missing orders defaults to the next date whose cutoff hasn't passed. Outbox
  `created_at` uses `clock_timestamp()`.
- Spec 03: Gemini via `generate_content` (not the Interactions API, which couldn't be verified offline).
  The busy lock is a RUNNING row in `assistant_turns` (no transaction held across model calls). The daily
  message limit counts turns. Later the provider was made switchable (OpenRouter default) and embeddings
  moved local because of free-tier caps. Spec 03's design.md has a "Provider update" section.
- Gemini quirk: `gemini-embedding-2` returns ONE vector for a plain list of strings; wrap each text in a
  `Content` (fixed, regression-tested).
- Specs 04 and 05 were written as extensions to make the project a fuller agentic-engineering
  curriculum; spec 03 got a turns table and partial-turn failure handling.
- Earlier advice given to the user (not implemented, recorded for context): keep the custom agent loop
  rather than rewrite on LangChain/LangGraph (optional later "spec 06" comparison on the same evals);
  keep the agent in the same backend (modular monolith), optionally a separate `assistant` container from
  the same image plus an import-linter boundary; MCP (spec 05) is the seam if the agent is ever split out.

- Provider refactor (2026-12-24): `app/agent/llm.py` + `embeddings.py` were replaced by the
  `app/agent/providers/` package. Strategy modules (`gemini.py`, `openai_compat.py`, `local.py`) are
  selected by a lazy registry (`providers/__init__.py`) from presets (`providers/config.py`), and one
  shared retry policy (`providers/retry.py`). Switching = `LLM_PROVIDER=...` in `.env`. Tests' fakes live
  in `providers/fakes.py`. The refactor also fixed a bug where `/assistant/status` reported the Gemini
  model while running on OpenRouter.

- Spec 04 (2026-12-24, cloud session): streaming via SSE with a background task registry and
  cooperative cancellation; OpenTelemetry tracing (Jaeger profile); Admin → Assistant turns; token budgets
  and `/metrics`; eval harness v2 (template-DB isolation, graders, judge + calibration, k trials,
  baselines, cassettes); replay-turn and scenario-from-turn. Deviations are at the end of spec 04's
  design.md.

## 6. Key files for the agent
- `backend/app/agent/runner.py`: turn loop, history trimming, parallel reads / sequential writes, busy
  lock, step limit, quota/upstream errors.
- `backend/app/agent/providers/`: `types.py` (LLMClient/EmbeddingClient protocols, messages, errors),
  `config.py` (presets + resolution), `gemini.py`, `openai_compat.py`, `local.py`, `retry.py`,
  `fakes.py` (ScriptedLLMClient, FakeEmbeddingClient), `__init__.py` (create_llm, get_embedder, describe).
- `backend/app/agent/tools/`: 15 tools (`base.py` registry/validation/redaction; `action_tools.py`
  confirm tools only create pending actions).
- `backend/app/services/assistant_actions.py`: confirm/reject (version check, expiry, claim, notes).
- `backend/app/agent/prompts.py`: versioned system prompt (bump `PROMPT_VERSION` on every change).
- `backend/evals/harness/` (cli, scenario, isolation, trials, graders/, cassette, report, compare) +
  `scenarios/<category>.yaml` (49), `rubrics/`, `judge_calibration/`, `cassettes/`, `baselines/`.
- `backend/app/agent/events.py` (turn events/sinks), `tasks.py` (background turns), `telemetry.py`,
  `timeline.py` (turn from Postgres), `replay.py`, `scenario_export.py`; `app/core/metrics.py`;
  `app/routers/admin_assistant.py`.
- Frontend assistant: `frontend/src/view/Assistant/*`, `redux/reducer/assistantSlice.ts`.
