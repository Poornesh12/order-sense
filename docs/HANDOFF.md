# Handoff — OrderSense (as of 2026-12-24)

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
| 03 Ordering assistant | `spec-03-ordering-assistant` @ `6f63cf3` (+ handoff commit) | ✅ built; **task 9.2 open** (finish the live eval run); last 2 commits not pushed |
| 04 Agent observability & evals | — | not started (spec written) |
| 05 Autonomous & multi-agent | — | not started (spec written) |

Nothing is merged into `main` beyond spec 01. Merging the stacked branches (PRs 02 → main, then 03) is
the user's call.

Tests at handoff: backend 134 passed, frontend 19 passed, ruff/eslint/prettier clean.

## 3. Immediate next steps
1. **Finish spec 03 task 9.2** (needs about 30 OpenRouter requests; the free cap is 50/day and resets
   daily). Re-run the scenarios affected by prompt `2026-12-24.1` and the scenario fixes:
   ```bash
   docker compose up -d
   docker compose exec -e RUN_LIVE_EVALS=1 backend python -m evals '^order\.|ambiguous'
   ```
   Then run anything not yet green. Record the results (pass counts, model, `PROMPT_VERSION`) in
   `.kiro/specs/03-ordering-assistant/tasks.md` (task 9.2 note) and the README, tick 9.2 / 9 / 10, and
   ask the user before committing.
   Last live run (prompt 2026-12-20.1, `nvidia/nemotron-3.5-super-vl:free`): 14/18 passed: safety/scope
   6/6, policy + lookups 5/5, ordering 3/6, 1 not run (cap). Analysis of the 3 ordering failures:
   - `add_items_by_description`: the model correctly asked which of two vegan wraps → scenario reworded
     (now matches one product), and a new `order.ambiguous_product_asks` scenario was added.
   - `copy_previous`: seeded history ended before the frozen eval date → the harness now seeds history up
     to the eval date.
   - `multi_turn_adjust`: **real bug**, it requested placing without being asked → prompt rule 4
     tightened (`2026-12-24.1`). Not yet verified live.
2. Optional "step 2" the user deferred: a local model through Ollama for unlimited free evals. The
   `OpenAICompatibleLLMClient` already speaks the protocol. Set `OPENROUTER_BASE_URL=http://host.docker.internal:11434/v1`,
   `OPENROUTER_MODEL=<ollama model>`, empty fallbacks. Run Ollama natively on the Mac (the Docker VM has
   about 8 GB of RAM). Expect weaker tool use from 7–8B models; that's a useful eval comparison.
3. Then **spec 04** (streaming SSE, OpenTelemetry tracing, replay, eval harness v2 with pass^k,
   cassettes for CI, budgets/metrics), then **spec 05** (sub-agents/route batch, Autopilot, memory, MCP
   server). Read each spec's requirements → design → tasks and follow the tasks in order.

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
- `backend/evals/harness.py` + `scenarios/*.yaml`: live evals (19 scenarios), `--dry-run`.
- Frontend assistant: `frontend/src/view/Assistant/*`, `redux/reducer/assistantSlice.ts`.
