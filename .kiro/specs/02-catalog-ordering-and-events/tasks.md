# Implementation Plan: Catalog, Ordering and Events

## Overview

Build the ordering core on top of spec 01: catalog → rules → drafts → suggestions → place/cancel with outbox → publisher worker → insights/alerts → screens. Paths are relative to the repository root.

**Rules for every task**
- Spec 01 must be complete.
- Business rules go in `services/ordering_rules.py` (pure). Services own transactions. CRUD stays scoped.
- Each schema change is an Alembic revision in the same task; the autogenerate no-diff test must stay green.
- Run `pytest` (and `npm test` for UI tasks) after every task.

## Tasks

- [x] 1. Catalog
  - [x] 1.1 Models + migration `0002_catalog` (accounts, products, menus, menu_items, delivery_locations, service_exceptions, indexes, checks)
    - _Requirements: 1.1_
  - [x] 1.2 Seed data: `backend/seed/catalog/*.json` (routes, accounts, locations, products, menus, exceptions); extend `cli seed`
    - _Requirements: 1.5_
  - [x] 1.3 Catalog CRUD + services + routers (routes, locations, location detail, menu with trigram search)
    - _Requirements: 1.2, 1.3, 1.4_

- [x] 2. Delivery dates and cutoffs
  - [x] 2.1 `core/time.py` (`now()`, business timezone) and `ordering_rules.delivery_dates`, `cutoff_at`, `check_delivery_date`, `check_before_cutoff` with unit tests (DST, exceptions, horizon)
    - _Requirements: 2.1, 2.2, 2.4, 2.5, 16.1_
  - [x] 2.2 `GET /delivery-locations/{id}/delivery-dates`
    - _Requirements: 2.3_

- [x] 3. Orders: drafts
  - [x] 3.1 Models + migration `0003_orders_events` (orders with partial unique index and `order_number_seq`, order_lines, outbox_events, alerts)
    - _Requirements: 3.1, 3.2, 9.1, 13.1_
  - [x] 3.2 `ordering_rules.validate_lines` with unit tests
    - _Requirements: 3.4, 3.5, 16.1_
  - [x] 3.3 `services/orders.py`: `create_draft`, `replace_lines`, `update_notes`, `delete_draft`, version and cutoff checks, audit events; routers
    - _Requirements: 3.1, 3.2, 3.3, 3.6, 3.7, 3.8, 3.9, 14.1, 14.2, 14.3_
  - [x] 3.4 Integration tests (scope, conflicts, unique active order incl. concurrent create)
    - _Requirements: 16.2_

- [x] 4. Suggestions and copy
  - [x] 4.1 Seed 8 weeks of placed order history (deterministic generator)
    - _Requirements: 1.5_
  - [x] 4.2 `ordering_rules.suggest` (unit tests), `services/suggestions.py`, `GET /suggestions`, `POST /apply-suggestions`
    - _Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 4.6_
  - [x] 4.3 `POST /copy-from` with skip/clamp report
    - _Requirements: 5.1, 5.2, 5.3_

- [x] 5. Checkpoint: draft lifecycle works end to end via `/docs`; tests pass.

- [x] 6. Place, cancel and the outbox
  - [x] 6.1 `events/contracts.py` (Pydantic models, Decimal as string) + JSON Schema files in `docs/events/` + drift test
    - _Requirements: 8.2, 8.3, 8.4, 8.5_
  - [x] 6.2 `events/outbox.py::enqueue` with 256 KB check
    - _Requirements: 8.1, 8.6, 8.7_
  - [x] 6.3 `orders.place` and `orders.cancel` (one transaction: order + audit + outbox; re-pricing report); routers
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 7.1, 7.2, 7.3, 7.4_
  - [x] 6.4 Atomicity tests (enqueue failure → nothing written)
    - _Requirements: 16.3_

- [x] 7. Publisher worker and local event bus
  - [x] 7.1 LocalStack init script (bus, debug queue, rule, target); ready-check for the bus
    - _Requirements: 10.1, 10.2, 10.4_
  - [x] 7.2 `EventPublisher` protocol, `EventBridgePublisher`, `FakePublisher`
    - _Requirements: 8.1, 10.2_
  - [x] 7.3 `worker.py`: claim query, batch publish, success/backoff/FAILED, per-order ordering, `orders.published_at`, graceful shutdown
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.6_
  - [x] 7.4 `publish_status` on orders; admin events list + retry
    - _Requirements: 9.7, 9.8_
  - [x] 7.5 Publisher tests (FakePublisher, concurrency) + `e2e` test against LocalStack
    - _Requirements: 16.4, 16.5_

- [x] 8. History, insights, alerts
  - [x] 8.1 Order list filters, detail with `allowed_actions`, timeline
    - _Requirements: 11.1, 11.2, 11.3_
  - [x] 8.2 `insights.missing_orders` and `insights.summary`
    - _Requirements: 12.1, 12.2, 12.3, 12.4_
  - [x] 8.3 Alerts service (raise on FAILED, auto-resolve on publish), list/resolve endpoints
    - _Requirements: 13.2, 13.3, 13.4_
  - [x] 8.4 Integration tests
    - _Requirements: 16.2_

- [x] 9. Checkpoint: place an order → see it in `ordersense-events-debug`; stop LocalStack → order goes FAILED after retries → alert appears → retry from admin → published and alert resolved.

- [x] 10. Ordering screens
  - [x] 10.1 Dashboard cards (missing orders, drafts, recent orders, alerts)
    - _Requirements: 15.1_
  - [x] 10.2 Order Builder step 1 (route/location/date with cutoffs) and step 2 (menu grid, suggestions, copy, save, conflict handling, unsaved-changes prompt)
    - _Requirements: 15.2, 15.3, 15.4, 15.9_
  - [x] 10.3 Review + place confirm; Order Detail with publish status polling, timeline, cancel
    - _Requirements: 15.5, 15.6, 15.9_
  - [x] 10.4 Orders list; Admin → Events
    - _Requirements: 15.7, 15.8_
  - [x] 10.5 Frontend tests (builder, conflict dialog, place, cancel)
    - _Requirements: 16.2_

- [x] 11. Final checkpoint
  - README: event contract, reading the debug queue, demo walkthrough
  - _Requirements: 10.3_
