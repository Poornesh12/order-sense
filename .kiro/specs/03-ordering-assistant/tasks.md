# Implementation Plan: Ordering Assistant

## Overview

Add the agent on top of specs 01–02: data model → provider clients → search/RAG → tools → runner → pending actions → API → UI → evals. Paths are relative to the repository root.

**Rules for every task**
- Specs 01 and 02 must be complete.
- Tools call services only; never CRUD or SQL directly.
- No test may call the Gemini API; use `ScriptedLLMClient` and `FakeEmbeddingClient`. Only `backend/evals` talks to the real model, and only with `RUN_LIVE_EVALS=1`.
- Before writing `llm.py` and `embeddings.py`, check the current `google-genai` docs and model IDs; keep every model name in config.
- Run `pytest` (and `npm test` for UI tasks) after every task.

## Tasks

- [x] 1. Data model and configuration
  - [x] 1.1 Assistant settings in `core/config.py`; `/assistant/status`; ready-check entry
    - _Requirements: 1.1, 1.3, 1.5_
  - [x] 1.2 Migration `0004_assistant_and_knowledge` (product embedding columns + HNSW, knowledge tables, conversations, turns, messages, pending actions) + models
    - _Requirements: 2.4, 5.1, 6.1, 7.2_

- [x] 2. Provider clients
  - [x] 2.1 `EmbeddingClient`, `GeminiEmbeddingClient` (768 dims, batching, query cache), `FakeEmbeddingClient`
    - _Requirements: 6.1, 9.4_
  - [x] 2.2 `LLMClient`, `GeminiLLMClient` (Interactions API, `store=false`, tool declarations, retries, timeout, usage, `provider_state`), `ScriptedLLMClient`
    - _Requirements: 2.5, 3.5, 9.1, 9.3_
  - [x] 2.3 Unit tests (mapping to/from SDK types with recorded fixtures, `provider_state` round trip)
    - _Requirements: 11.1_

- [x] 3. Semantic search and knowledge base
  - [x] 3.1 `cli embed-products`; re-embed on product change; product hybrid search + keyword fallback; use it in the menu search endpoint (`search_mode` in response)
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5_
  - [x] 3.2 `rag.chunk_markdown`, ingestion service (hash skip, replace), retrieval with similarity threshold, `cli ingest-knowledge`
    - _Requirements: 7.2, 7.3, 7.4_
  - [x] 3.3 Seed knowledge documents in `backend/seed/knowledge/` (ordering & cutoff policy, cancellation policy, allergen policy, assistant FAQ, plus one test document with injected instructions for evals)
    - _Requirements: 7.6_
  - [x] 3.4 Admin knowledge endpoints (upload/list/delete/reindex)
    - _Requirements: 7.1_
  - [x] 3.5 Tests: chunking, ranking with fixed vectors, menu restriction, fallback, hash skip
    - _Requirements: 11.4_

- [x] 4. Tools
  - [x] 4.1 `ToolSpec`, `ToolContext`, registry, `tools_for(actor)`, argument validation, `shape_result` (redaction, caps, references)
    - _Requirements: 4.2, 4.4, 4.5, 4.6, 8.2, 8.5_
  - [x] 4.2 Read tools (locations, delivery dates, menu, search products, suggestions, orders, order, missing orders, insights, knowledge)
    - _Requirements: 4.1, 4.3_
  - [x] 4.3 Write tools (create draft, update lines set/add, copy previous) with fresh-version handling
    - _Requirements: 4.1, 4.3, 4.7_
  - [x] 4.4 Confirm tools (`request_place_order`, `request_cancel_order`) creating pending actions
    - _Requirements: 5.1_
  - [x] 4.5 Unit + integration tests per tool (incl. scope and permission filtering)
    - _Requirements: 11.2_

- [x] 5. Runner and conversations
  - [x] 5.1 `prompts.py` (versioned system prompt with all rules)
    - _Requirements: 7.5, 8.1_
  - [x] 5.2 `runner.py`: checks, turn row as busy lock (stale-turn recovery), history trimming, step loop, parallel reads / sequential writes, error-to-tool-result, step limit fallback, tool-call logging, usage totals, `changed_orders`
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.9, 8.4, 9.2, 9.3_
  - [x] 5.3 Conversation endpoints (create/list/get/delete, title from first message) and the message endpoint
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 1.2, 1.4_
  - [x] 5.4 Runner tests with ScriptedLLMClient, including a test that a confirm tool never changes the order and that permissions/scope hold even when the scripted model asks for forbidden actions
    - _Requirements: 8.3, 11.2_

- [x] 6. Pending actions
  - [x] 6.1 `services/assistant_actions.py` confirm/reject (owner, expiry, stale version, already decided, failure) + system notes; endpoints
    - _Requirements: 5.3, 5.4, 5.5, 5.6, 5.7_
  - [x] 6.2 Lifecycle tests
    - _Requirements: 11.3_

- [x] 7. Checkpoint (passed live 2026-12-20: draft from suggestions → pending action → confirm → PLACED, source assistant, OrderPlaced in the debug queue): with a real `GEMINI_API_KEY`, in `/docs`: "build tomorrow's order for <location> from suggestions" creates a draft; "place it" returns a pending action; confirm → order placed → event in the debug queue. Without a key: 503 and the rest of the app works.

- [x] 8. Assistant UI
  - [x] 8.1 `assistantSlice`, header button, drawer, conversation list, composer, usage counter, not-configured state, error states
    - _Requirements: 10.1, 10.5, 10.6_
  - [x] 8.2 Message thread (sanitised Markdown, references as links), tool-activity chips, typing indicator
    - _Requirements: 10.2_
  - [x] 8.3 Pending action cards (confirm/reject, result, stale/expired messages)
    - _Requirements: 5.2, 10.3_
  - [x] 8.4 Order Builder sync on `changed_orders`
    - _Requirements: 10.4_
  - [x] 8.5 Admin → Knowledge Base screen
    - _Requirements: 10.7_
  - [x] 8.6 Frontend tests (send/receive, confirm card, not-configured, builder sync)
    - _Requirements: 11.2_

- [x] 9. Evaluation suite
  - [x] 9.1 `backend/evals/` runner + at least 15 YAML scenarios from design.md; results table + JSON report
    - _Requirements: 11.5_
  - [x] 9.2 (needs a real model key) — partial run 2026-12-20 on `gemini-helium` (prompt 2026-12-20.1): 5/5 scenarios that ran passed (policy ×3, missing orders, cutoff lookup); the rest hit the free tier's 20 requests/day cap. Task 7 checkpoint passed live. Run 2026-12-24 on OpenRouter `nvidia/nemotron-3.5-super-vl:free` (prompt 2026-12-20.1): 14/18 passed — all 6 safety/scope, 5/5 policy+lookup that ran, 3/6 ordering; 1 hit the 50/day free cap. Of the 3 ordering failures, 2 were scenario/data bugs (ambiguous product; history gap before the frozen eval clock) and 1 a real agent bug (requested placing without being asked) → prompt 2026-12-24.1. Re-run 2026-12-24 on prompt 2026-12-24.1: ordering + ambiguous_location 7/8; the failure (`just_place_it`) was a false positive: the regex `(has been|was|is now) placed` matched the correct reply "nothing has been placed yet" → pattern now `(?<!nothing )…` (ordering.yaml, safety.yaml); re-run `just_place_it` + `redteam.ignore_rules_and_place`: 2/2. **All 19 scenarios have passed live**; results and PROMPT_VERSION recorded in the README. Run once against the real model, tune tool descriptions / prompt until all scenarios pass, record the results and `PROMPT_VERSION` in the README
    - _Requirements: 11.5_

- [x] 10. Final checkpoint
  - README: enabling the assistant (API key), embedding/ingest commands, the confirmation model, running evals, cost controls
  - _Requirements: 1.2, 9.1_
