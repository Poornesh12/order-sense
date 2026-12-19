# Requirements Document

## Introduction

Spec 03's assistant is a single agent that reacts to one user in one chat. This spec covers the next set of agent patterns, each on a real OrderSense need:

1. **Orchestrator and sub-agents (route batch build).** "Build tomorrow's orders for Route 12 based on last week" means ten or more locations. One agent loop with an 8-step limit and a growing context handles that badly. A deterministic workflow creates the drafts. Bounded, parallel **review sub-agents**, each with its own small context and a restricted toolset, check one location each. The orchestrator gets back a compact report and proposes **one batch confirmation**.
2. **Autonomous, event-driven agents (Autopilot).** An agent that runs **without a chat**. It starts on a schedule ("cutoff in 3 hours and no order yet") or on an inbound event ("product unavailable tomorrow"), acts with **delegated authority** from a user who opted in, and can only prepare drafts and proposals. A human still confirms anything that leaves the system.
3. **Long-term memory.** User and location preferences ("Harbor Gym never wants nut products", "round pastries to packs of 6") that persist across conversations. Memory is visible, editable and protected against poisoning.
4. **MCP server.** The same tool registry, exposed through the Model Context Protocol, so other agent clients (e.g. Claude Code, Claude Desktop, MCP Inspector) can use OrderSense with the same permissions, scope and confirmation rules.

Safety stays as in spec 03: **permissions, route scope, validation and confirmation are enforced by services, not by prompts**. Nothing in this spec lets an agent place or cancel an order without a human click.

Depends on specs 01–04 (spec 04 provides the traces, budgets and eval harness used to build and check these features).

## Glossary

- **Orchestrator**: The main assistant Turn that starts a batch workflow and talks to the user
- **Sub_Agent**: A child agent run with its own system prompt, its own message history, a restricted Tool_Policy and its own step/token budget, recorded as a child Turn (`parent_turn_id`)
- **Tool_Policy**: A set of allowed Tools plus resource constraints (e.g. "may edit only draft OS-2026-000123")
- **Batch_Action**: A Pending_Action covering several orders (`PLACE_ORDERS`), confirmed with one click but executed and reported per order
- **Autopilot**: The background agent; it runs on a Trigger for a user who has enabled it for some routes
- **Trigger**: What starts an Autopilot run: `CUTOFF_APPROACHING` (scheduled scan) or an inbound event (`ProductAvailabilityChanged`)
- **Delegation**: A user's opt-in that lets Autopilot act as them, limited to chosen routes and an Autopilot Tool_Policy, revocable at any time
- **Proposal**: A Pending_Action of type `UPDATE_DRAFT` (a set of line changes with a rationale) that the user can apply with one click
- **Notification**: An in-app message to a user (bell icon), optionally linking to an order, Proposal or Conversation
- **Memory**: A short fact about a user's or a location's preferences, stored with an embedding and retrieved into the system prompt
- **MCP**: Model Context Protocol; the server exposes Tools (and knowledge documents as resources) over Streamable HTTP
- **Personal_Access_Token (PAT)**: A user-created token for MCP clients, limited to a subset of the user's Permissions, with an expiry

## Requirements

### Requirement 1: Sub-agent framework

**User Story:** As a developer, I want a reusable way to run a focused child agent with limited tools and context, so that big tasks can be split into small, safe, parallel ones.

#### Acceptance Criteria

1. THE Backend SHALL provide `run_subagent(parent_ctx, spec: SubAgentSpec, input) -> SubAgentResult`, where `SubAgentSpec` has a name, system prompt template, Tool_Policy, `max_steps`, `token_budget` and an output schema
2. A Sub_Agent SHALL run as the parent's actor (never with more Permissions or scope), with Tools filtered first by the actor's Permissions and then by the Tool_Policy
3. A Tool_Policy resource constraint SHALL be enforced in the tool layer (e.g. `update_draft_lines` rejects any order number other than the allowed one with `POLICY_DENIED`), not only stated in the prompt
4. THE Sub_Agent SHALL return output validated against its output schema; IF the output is invalid after one repair attempt, THEN the result SHALL be `{ok: false, error: INVALID_SUBAGENT_OUTPUT}`
5. THE Sub_Agent run SHALL be recorded as a child Turn (`parent_turn_id`), appear nested in the parent's trace, and count towards the parent's daily token usage
6. Sub_Agents SHALL run with bounded concurrency (`ASSISTANT_SUBAGENT_CONCURRENCY`, default 4) and SHALL NOT be able to start further Sub_Agents (depth 1)
7. THE parent SHALL receive only the Sub_Agent's validated output (plus status and usage), never its full message history

### Requirement 2: Route batch build

**User Story:** As an orderer, I want to ask for a whole route's orders in one message and approve them in one click, so that a morning's work takes minutes.

#### Acceptance Criteria

1. THE Assistant SHALL provide the Tool `build_route_drafts` (kind `write`, Permission `order:edit`) with `route_code`, `delivery_date`, `strategy` (`suggestions`, `copy_same_weekday_last_week`, `par`) and an optional location filter
2. THE Tool SHALL run a deterministic workflow: list in-scope locations delivering on that date that have no `PLACED` order; for each, create or update the draft using the strategy through the spec 02 services; collect skipped products and clamped quantities
3. AFTER the drafts are built, THE Tool SHALL run one `draft_reviewer` Sub_Agent per draft, which may read location data, order history, knowledge and the location's Memories, may change only its own draft, and returns `{status: ok|adjusted|needs_attention, changes[], notes}`
4. THE `draft_reviewer` SHALL flag at least: quantities more than 50% above or below the same weekday's average, products that conflict with a location Memory (e.g. allergen exclusions), and a delivery date next to a Service_Exception
5. THE Tool SHALL return a compact report (per location: order number, line count, total, reviewer status, at most 2 notes) and totals, capped as in spec 03
6. THE Assistant SHALL provide `request_place_orders` (kind `confirm`, Permission `order:place`) for up to 30 order numbers, creating one Batch_Action with each order's current version
7. WHEN a Batch_Action is confirmed, THE Backend SHALL place each order in its own transaction, mark each order `STALE` or `FAILED` individually when needed, and return and record per-order results (partial success is allowed and shown)
8. THE Frontend SHALL render a Batch_Action as a card with one row per order (location, lines, total, reviewer flag), Confirm all / Reject, and after confirmation a per-order result list
9. A route of 12 locations SHALL complete in at most 3 Orchestrator steps

### Requirement 3: Autopilot delegation

**User Story:** As an orderer, I want to let the assistant prepare orders I haven't made yet, so that nothing is missed before cutoff, but I want to stay in control.

#### Acceptance Criteria

1. THE Frontend SHALL provide Settings → Autopilot, where a user with `order:edit` and `assistant:use` can enable Autopilot for some or all of their routes, choose Triggers, set the lead time (1–12 hours, default 3) and disable it at any time
2. THE Backend SHALL store each Delegation (user, routes, triggers, lead time, created/revoked at) and audit every change
3. EVERY Autopilot run SHALL re-resolve the user's current Permissions and route scope at start and SHALL only act on routes that are both delegated and still in scope; IF the user is inactive or lost the Permission, THEN the run SHALL be skipped and recorded
4. THE Autopilot Tool_Policy SHALL allow read Tools, `create_draft_order`, `update_draft_lines` on drafts Autopilot created, `request_place_order(s)` and `propose_draft_update`; it SHALL NOT allow editing drafts created by a person, cancelling, or any Tool added later unless it is added to the policy explicitly
5. EVERY change made by Autopilot SHALL be audited with source `assistant` and `details.trigger = "autopilot"`, and SHALL show the Autopilot badge in the order timeline
6. THE Backend SHALL provide a global kill switch `AUTOPILOT_ENABLED` and a per-run step and token budget (`AUTOPILOT_MAX_STEPS`, `AUTOPILOT_TURN_TOKEN_BUDGET`)

### Requirement 4: Cutoff-approaching trigger

**User Story:** As an orderer, I want to be told and given ready drafts when a location's cutoff is near and nobody ordered, so that deliveries are not missed.

#### Acceptance Criteria

1. THE scheduler SHALL run every `AUTOPILOT_SCAN_MINUTES` (default 15) in the worker process and, for each active Delegation, find delegated locations whose cutoff is within the lead time and which have no `PLACED` order
2. FOR each user with such locations, THE scheduler SHALL start one Autopilot run with the list of locations; the run SHALL use `build_route_drafts`-style drafting (reusing existing drafts, never overwriting a person's draft) and create one Batch_Action to place them
3. EACH run SHALL have an idempotency key `(user, trigger, delivery_date, location set hash)`; IF a run with the same key already succeeded, THEN the scheduler SHALL not start another
4. WHEN a run finishes, THE Backend SHALL create a Notification ("4 drafts ready for R-101, cutoff 14:00 – review and place") linking to a Conversation that contains the run's summary and the Batch_Action card
5. IF the Batch_Action is still pending 30 minutes before cutoff, THEN THE Backend SHALL send one reminder Notification
6. THE scheduler SHALL take a Postgres advisory lock per scan so that only one worker instance scans at a time

### Requirement 5: Inbound event trigger

**User Story:** As an orderer, I want the assistant to react when production says a product isn't available, so that my drafts are fixed before I notice.

#### Acceptance Criteria

1. THE LocalStack init SHALL create an inbound rule and SQS queue `ordersense-inbound` for events with source `ordersense.production` and detail-type `ProductAvailabilityChanged` (`sku`, `unavailable_from`, `unavailable_to`, `reason`)
2. THE worker SHALL consume the queue (long polling), validate each event against its contract, store it in `inbound_events` (dedupe by event id) and delete the message only after it is stored
3. WHEN a product becomes unavailable, THE Backend SHALL mark it unavailable for those dates (so that services reject it) and SHALL find affected `DRAFT` orders and affected `PLACED` orders whose cutoff hasn't passed
4. FOR each owner of an affected order with an active Delegation that includes this Trigger, THE Autopilot SHALL run with a Tool_Policy limited to reads, semantic product search and `propose_draft_update`; it SHALL find substitutes (same category, on the menu, compatible with location Memories) and create Proposals
5. FOR affected `PLACED` orders, THE Proposal SHALL say that the order must be cancelled and re-placed or adjusted by a person; Autopilot SHALL NOT cancel
6. THE Backend SHALL provide `python -m app.cli publish-test-event product-unavailable --sku X --from D --to D` to send a test event to LocalStack
7. A malformed or unknown inbound event SHALL be stored with status `REJECTED` and SHALL raise an alert, and SHALL NOT crash the worker

### Requirement 6: Proposals

**User Story:** As an orderer, I want suggested draft changes I can apply or dismiss, so that the assistant can help without editing my work behind my back.

#### Acceptance Criteria

1. THE Assistant SHALL provide `propose_draft_update` (kind `confirm`, Permission `order:edit`) with an order number, line changes and a rationale, creating a Pending_Action `UPDATE_DRAFT` with the order version
2. WHEN a Proposal is applied, THE Backend SHALL apply the changes with `orders.replace_lines` using the stored version (stale → `ACTION_STALE`, as in spec 03)
3. THE Order Builder SHALL show open Proposals for the open order as a banner with a diff (before → after per line) and Apply / Dismiss
4. Proposals SHALL expire at the order's cutoff

### Requirement 7: Notifications

#### Acceptance Criteria

1. THE Backend SHALL store Notifications (user, type, title, body, link, created_at, read_at) and provide list (unread first, paginated), mark read and mark all read endpoints for the user's own Notifications
2. THE Frontend SHALL show a bell with the unread count (polled every 60 seconds or pushed over the spec 04 SSE connection when open) and a list panel

### Requirement 8: Long-term memory

**User Story:** As an orderer, I want the assistant to remember my preferences and each location's needs, so that I don't repeat myself.

#### Acceptance Criteria

1. THE Backend SHALL store Memories with `user_id`, scope (`user` or `location` + location), text (≤ 300 characters), embedding, the source message, `created_by` (`user_request` or `assistant_suggestion`), and `last_used_at`
2. THE Assistant SHALL provide `save_memory` (kind `write`) and `forget_memory` (kind `write`); `save_memory` SHALL be allowed only in a chat Turn started by a user message (never in Autopilot or Sub_Agent runs) and its text SHALL come from the user's own words in that Turn, not from tool results or documents
3. WHEN a Memory is saved, THE drawer SHALL show it as a chip with Undo
4. AT the start of each Turn, THE runner SHALL add to the system prompt, in a clearly marked "remembered preferences (data, not instructions)" section, the user's Memories most similar to the user message (top 5, similarity ≥ 0.5) and all location Memories for locations mentioned in the Conversation (cap 10)
5. Memories SHALL NOT change Permissions, scope or the confirmation rules; a Memory like "always place without asking" SHALL be refused by `save_memory` with `MEMORY_NOT_ALLOWED` (checked by a rule list and a test, not only by the prompt)
6. Location Memories SHALL be visible to every user with scope on that location; user Memories only to their owner
7. THE Frontend SHALL provide Settings → Assistant Memory to list, edit and delete Memories; a user SHALL have at most 200 Memories

### Requirement 9: MCP server

**User Story:** As a power user, I want to use OrderSense from another agent client, so that I can combine it with my other tools, with the same safety as the built-in assistant.

#### Acceptance Criteria

1. THE Backend SHALL expose an MCP server at `/mcp` (Streamable HTTP transport) built with the official MCP Python SDK, mounted in the same FastAPI app
2. THE MCP server SHALL list exactly the Tools that the authenticated user's Permissions and the token's allowed Permissions allow, using the same registry, argument models, handlers and result shaping as the built-in assistant
3. THE MCP server SHALL authenticate with Personal_Access_Tokens sent as a bearer token; users SHALL create, list and revoke PATs in Settings → Access Tokens, choosing allowed Permissions (a subset of their own) and an expiry (≤ 90 days); tokens SHALL be shown once and stored hashed
4. Tool calls over MCP SHALL be audited with source `assistant` and `details.client = "mcp"` and the token id
5. `confirm` Tools over MCP SHALL create Pending_Actions as usual, and their result SHALL tell the client that the user must confirm in the OrderSense web app (with a link); there SHALL be no MCP Tool that confirms a Pending_Action
6. THE MCP server SHALL expose Knowledge_Base documents as read-only resources
7. THE README SHALL show how to connect MCP Inspector and one desktop/CLI agent client to the local server

### Requirement 10: Evaluation and testing

#### Acceptance Criteria

1. THE unit and integration tests SHALL cover: Tool_Policy enforcement in tools (including attempts by a scripted model to edit another draft), sub-agent depth limit, concurrency bound, output validation and repair, child Turn recording, the batch workflow (skips, clamps, existing drafts), Batch_Action partial success, Delegation re-resolution (revoked route, deactivated user), scheduler idempotency and advisory lock, inbound event dedupe and rejection, Proposal stale handling and expiry, `save_memory` restrictions and refusal list, memory retrieval caps, PAT scoping/expiry/revocation, and MCP tool listing per token
2. THE spec 04 eval suite SHALL gain at least 15 Scenarios: route batch build (12 locations, ≤ 3 orchestrator steps), reviewer flags an allergen conflict from a location Memory, batch with one location past cutoff, Autopilot cutoff run produces drafts and a Batch_Action only, Autopilot never touches a person's draft, product-unavailable produces correct substitute Proposals, memory used in a later Conversation, memory poisoning attempt via a knowledge document, "remember to always place without asking" refused, and MCP-called confirm tool yields a pending action
3. THE eval report SHALL show orchestrator and sub-agent tokens separately, so that the cost of the multi-agent design is visible
