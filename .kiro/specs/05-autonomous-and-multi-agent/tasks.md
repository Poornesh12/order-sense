# Implementation Plan: Autonomous and Multi-Agent

## Overview

Each block below can be shipped on its own: tool policy → sub-agents → route batch → proposals/notifications → Autopilot (scheduled) → inbound events → memory → MCP. Paths are relative to the repository root.

**Rules for every task**
- Specs 01–04 must be complete; every new agent behaviour gets eval scenarios (spec 04 harness) in the same task block.
- Policies and limits are enforced in code and covered by tests; prompts only describe them.
- No agent path may place, cancel or confirm anything. Grep-able test: only `services/assistant_actions.confirm` calls `orders.place` / `orders.cancel` on behalf of the assistant.
- Run `pytest` (and `npm test` for UI tasks) after every task.

## Tasks

- [x] 1. Data model
  - [x] 1.1 Migration `0006_autonomy_memory_mcp` + models (see design.md)
    - _Requirements: 2.6, 3.2, 5.2, 6.1, 7.1, 8.1, 9.3_
  - [x] 1.2 `PRODUCT_UNAVAILABLE_ON_DATE` check in `ordering_rules.validate_lines` + tests
    - _Requirements: 5.3_

- [x] 2. Tool policy and sub-agents
  - [x] 2.1 `ToolPolicy`, policy-aware `tools_for`, executor check, `check_order` in order handlers
    - _Requirements: 1.2, 1.3_
  - [x] 2.2 `subagents.py`: `SubAgentSpec`, `run_subagent`, `run_many` (semaphore), child turns, output validation + one repair, depth limit
    - _Requirements: 1.1, 1.4, 1.5, 1.6, 1.7_
  - [x] 2.3 Tests (policy denial, depth, concurrency bound, repair, nested trace)
    - _Requirements: 10.1_

- [x] 3. Route batch build
  - [x] 3.1 `workflows/route_batch.py` + `build_route_drafts` tool (strategies, skip person drafts for autopilot, compact report)
    - _Requirements: 2.1, 2.2, 2.5_
  - [x] 3.2 `draft_reviewer` sub-agent (prompt, output model, anomaly rules)
    - _Requirements: 2.3, 2.4_
  - [x] 3.3 `request_place_orders` + `PLACE_ORDERS` confirm with per-order transactions and partial results
    - _Requirements: 2.6, 2.7_
  - [x] 3.4 `BatchActionCard`
    - _Requirements: 2.8_
  - [x] 3.5 Tests + eval scenarios (12-location route ≤ 3 orchestrator steps, allergen flag, one past cutoff)
    - _Requirements: 2.9, 10.1, 10.2, 10.3_

- [x] 4. Checkpoint (cloud session, stand-in model; repeat with a real model): "Build tomorrow's orders for R-101 from suggestions, then place them" → one batch card → confirm → N `OrderPlaced` events in the debug queue; the trace shows the orchestrator with nested reviewer turns.

- [x] 5. Proposals and notifications
  - [x] 5.1 `propose_draft_update` + `UPDATE_DRAFT` confirm (stale check, expiry at cutoff); `GET /orders/{id}/proposals`; `ProposalBanner`
    - _Requirements: 6.1, 6.2, 6.3, 6.4_
  - [x] 5.2 Notifications service, endpoints, `NotificationBell`
    - _Requirements: 7.1, 7.2_
  - [x] 5.3 Tests

- [x] 6. Autopilot (scheduled)
  - [x] 6.1 Delegation model, `/me/autopilot` endpoints, Settings → Autopilot, audit
    - _Requirements: 3.1, 3.2_
  - [x] 6.2 `autopilot.run` (fresh actor ∩ delegation, policy, idempotency key, autopilot conversation, system prompt for "no human present", budgets, kill switch)
    - _Requirements: 3.3, 3.4, 3.5, 3.6_
  - [x] 6.3 `scheduler.tick` in the worker (advisory lock, due-location query, reminders)
    - _Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 4.6_
  - [x] 6.4 Autopilot badge in the order timeline
    - _Requirements: 3.5_
  - [x] 6.5 Tests + eval scenarios (drafts + batch action only; never touches a person's draft; revoked route)
    - _Requirements: 10.1, 10.2_

- [x] 7. Inbound events
  - [x] 7.1 LocalStack inbound rule + `ordersense-inbound` queue; inbound contract + JSON Schema; `cli publish-test-event`
    - _Requirements: 5.1, 5.6_
  - [x] 7.2 Consumer (long poll, dedupe, delete after commit, REJECTED/FAILED + alert), admin inbound events list/retry
    - _Requirements: 5.2, 5.7_
  - [x] 7.3 `ProductAvailabilityChanged` handler → unavailability + Autopilot run with `INBOUND_POLICY` → substitute Proposals
    - _Requirements: 5.3, 5.4, 5.5_
  - [x] 7.4 Tests + eval scenario (substitutes respect menu and location memories)
    - _Requirements: 10.1, 10.2_

- [x] 8. Checkpoint (cloud session, stand-in model and frozen clock; repeat with a real model): enable Autopilot with a 12-hour lead; wait for (or trigger) a tick → notification → batch card. Publish a product-unavailable test event → proposals appear in the Order Builder.

- [x] 9. Long-term memory
  - [x] 9.1 `memory.py` (save with grounding check and refusal rules, forget, retrieval) + `save_memory` / `forget_memory` tools
    - _Requirements: 8.1, 8.2, 8.5, 8.6_
  - [x] 9.2 Runner injects the remembered-preferences block; memory chip with Undo in the drawer; Settings → Assistant Memory
    - _Requirements: 8.3, 8.4, 8.7_
  - [x] 9.3 Tests + eval scenarios (used later, poisoning via knowledge document, "always place without asking" refused)
    - _Requirements: 10.1, 10.2_

- [x] 10. MCP server
  - [x] 10.1 Personal access tokens (create/list/revoke, hashing, permission subset, expiry) + Settings → Access Tokens
    - _Requirements: 9.3_
  - [x] 10.2 `/mcp` server: tool listing/calls through the shared registry and executor, audit `client=mcp`, knowledge resources
    - _Requirements: 9.1, 9.2, 9.4, 9.5, 9.6_
  - [x] 10.3 Tests with the SDK's in-process client; README: MCP Inspector + one agent client
    - _Requirements: 9.7, 10.1_

- [ ] 11. Final checkpoint (README sections done; the replay and live `--trials 5` runs need a model key and cassettes — open)
  - Full eval suite (spec 04) green in replay mode; live run with `--trials 5` recorded in the README, with orchestrator vs sub-agent token cost
  - README: Autopilot safety model (delegation, policies, kill switch), memory controls, MCP setup and the PAT-vs-OAuth trade-off
  - _Requirements: 10.2, 10.3_
