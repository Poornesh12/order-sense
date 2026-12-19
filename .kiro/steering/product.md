# Product: OrderSense

OrderSense is an **agentic ordering platform** for a commissary (a central kitchen) that supplies fresh food to delivery locations such as micro-markets, cafés and kiosks. Delivery locations are grouped into **routes**. Ordering staff decide, for each location and delivery date, how much of each product to send. OrderSense helps them do that quickly and correctly, and includes an **AI assistant** that can find products, suggest quantities, build draft orders and answer policy questions in plain language.

When an order is placed, OrderSense publishes an **`OrderPlaced` event to an event bus** (Amazon EventBridge; LocalStack locally). Downstream systems such as production planning and logistics consume those events. OrderSense never calls them directly.

## Users and roles

| Role | Who | Can do |
|---|---|---|
| `orderer` | Ordering staff | Create, edit, place and cancel orders for the routes assigned to them; use the assistant |
| `manager` | Ordering leads | Everything an orderer can do, plus insights for their routes |
| `admin` | Platform admins | Manage users, roles and route access; manage the assistant's knowledge base; monitor event publishing; see all routes |

Access is enforced twice: **permissions** decide which actions a user may take, and **route assignment** decides which locations and orders they can see. The assistant always acts as the signed-in user, with exactly that user's permissions and scope.

## Core flows

1. **Sign in** with email and password (no external SSO).
2. **Build an order:** choose a delivery location and delivery date → see the location's menu with **suggested quantities** → adjust → save as a **draft**.
3. **Review and place** before the location's **order cutoff**. Placing locks the order and publishes `OrderPlaced` through a transactional outbox.
4. **Cancel** a placed order before cutoff (publishes `OrderCancelled`).
5. **Track:** order history, and a dashboard of locations that still have no order for upcoming delivery dates.
6. **Ask the assistant**, e.g. "Build tomorrow's orders for Route 12 based on last week" or "What's the cutoff for Harbor Gym?". The assistant can read data and edit drafts on its own, but **placing or cancelling always needs an explicit click from the user** (a confirmation card).
7. **Batch a route:** "build tomorrow's orders for R-101" builds every missing draft, has a reviewer sub-agent check each one, and proposes one batch confirmation (spec 05).
8. **Autopilot (opt-in):** near cutoff, or when production reports a product unavailable, a background agent prepares drafts and proposals as the user and notifies them. It never places or cancels (spec 05).
9. **Use OrderSense from other agent clients** through its MCP server, with personal access tokens and the same rules (spec 05).

## Spec roadmap

| Spec | Adds | Agentic engineering focus |
|---|---|---|
| 01 Foundation and auth | Stack, auth, permissions, route scope, audit | The security model every agent inherits |
| 02 Catalog, ordering and events | Ordering services, outbox, EventBridge | Deterministic services that tools wrap |
| 03 Ordering assistant | Tool-calling agent, RAG, pending actions, first evals | Agent loop, tool design, human-in-the-loop, grounding |
| 04 Observability and evals | Streaming, tracing, replay, eval harness v2, budgets | Measuring and safely changing agents |
| 05 Autonomous and multi-agent | Sub-agents, route batch, Autopilot, memory, MCP | Orchestration, delegated autonomy, memory, protocols |

## Glossary

| Term | Meaning |
|---|---|
| Route | A group of delivery locations served together (e.g. `R-101`) |
| Account | The customer that owns one or more delivery locations |
| Delivery location | A place that receives deliveries. It has delivery weekdays, a cutoff rule and one active menu |
| Menu | The products a location may order, with price and optional min / max / par quantities |
| Cutoff | The latest moment an order for a delivery date can be placed, edited or cancelled |
| Draft | An unplaced order; freely editable until cutoff |
| Suggestion | A proposed quantity per product, from recent order history (or par level) |
| Outbox | A table written in the same DB transaction as the order change; a worker publishes its rows to the event bus |
| Pending action | An assistant-proposed place/cancel that waits for the user's confirmation |
| Knowledge base | Policy/FAQ documents the assistant can search (RAG over pgvector) |
| Turn / trace | One user message and everything the agent did for it; recorded in Postgres and as an OpenTelemetry trace |
| Sub-agent | A focused child agent run with a restricted tool policy, used by the main assistant (e.g. draft reviewer) |
| Autopilot | The opt-in background agent that acts with a user's delegated (and narrowed) authority |
| Proposal | A pending action that suggests draft line changes for the user to apply |
| Memory | A saved user or location preference the assistant retrieves into its context |

## Out of scope (for now)

- AWS infrastructure as code (CDK). Everything runs locally in Docker; the code is written so it can move to AWS later.
- External SSO / identity providers.
- Payments, invoicing, inventory and production planning (downstream consumers of the events).
- Mobile apps.
