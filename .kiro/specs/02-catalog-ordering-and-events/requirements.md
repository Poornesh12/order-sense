# Requirements Document

## Introduction

This spec adds OrderSense's business core:

- **The catalog:** routes, accounts, delivery locations, products, menus, delivery schedules and cutoffs.
- **The ordering workflow:** drafts, suggested quantities, copying a previous order, review, placing and cancelling.
- **Event publishing:** placed and cancelled orders are published to **Amazon EventBridge** (LocalStack locally) through a **transactional outbox** and a publisher worker. OrderSense does not call downstream systems directly; the event bus is the only way an order leaves the system.
- **Supporting features:** order history, an order timeline, missing-order insights, alerts for publishing failures, and the frontend screens for all of the above.

Every service built here is also used by the assistant in spec 03, so each one must work the same whether it is called by a router or by an agent tool.

Depends on spec 01 (auth, permissions, route scope, database layer, Alembic, envelope, audit).

## Glossary

- **Delivery_Location**: A place that receives deliveries. It belongs to one Account and one Route, and has delivery weekdays, a cutoff rule and one Menu
- **Menu**: A list of Menu_Items. A Menu_Item has a product, unit price, `min_qty`, `max_qty`, `par_qty` and an availability flag
- **Delivery_Date**: A date on which a Delivery_Location can receive an order: one of its delivery weekdays, not a Service_Exception date, and within the ordering horizon
- **Service_Exception**: A date on which a Delivery_Location (or all locations) receives no delivery, e.g. a holiday
- **Cutoff**: `(delivery_date − cutoff_days_before) at cutoff_time`, in `BUSINESS_TIMEZONE`
- **Order**: One order per Delivery_Location per Delivery_Date, with status `DRAFT`, `PLACED` or `CANCELLED`
- **Order_Line**: A product and quantity on an Order, with the unit price at the time it was last saved or placed
- **Suggestion**: A proposed quantity per Menu_Item, from order history or `par_qty`
- **Outbox_Event**: A row written in the same transaction as an order change, later published to the Event_Bus by the Publisher
- **Event_Bus**: The EventBridge bus named by `EVENT_BUS_NAME`
- **Publisher**: The `worker` process that publishes Outbox_Events
- **Actor**: The current user plus the source (`ui`, `assistant`, `system`)

## Requirements

### Requirement 1: Catalog data

**User Story:** As an orderer, I want to browse my routes, locations and their menus, so that I know where and what I can order.

#### Acceptance Criteria

1. THE system SHALL store routes, accounts, delivery locations, products, menus, menu items and service exceptions, created through Alembic migrations
2. THE Backend SHALL provide scoped read endpoints: `GET /api/v1/routes`, `GET /api/v1/delivery-locations` (filters: `route_id`, `q`, `delivers_on`), `GET /api/v1/delivery-locations/{id}` and `GET /api/v1/delivery-locations/{id}/menu`
3. WHEN a location's menu is requested, THE Backend SHALL return only active products, with unit price, min, max and par quantities, availability, category and allergens
4. THE Backend SHALL support product search on the menu endpoint (`q`) by name or SKU, case-insensitive and typo-tolerant (pg_trgm)
5. THE seed command SHALL load demo catalog data: at least 3 routes, 4 accounts, 12 delivery locations, 40 products in 5 categories, 3 menus, 2 service exceptions, and 8 weeks of placed order history for suggestions

### Requirement 2: Delivery dates and cutoffs

**User Story:** As an orderer, I want the app to know when each location can receive deliveries and when I must order by, so that I don't order for impossible dates or miss cutoffs.

#### Acceptance Criteria

1. THE Backend SHALL compute a location's Delivery_Dates from its delivery weekdays, the Service_Exceptions and an ordering horizon of `ORDER_HORIZON_DAYS` (default 14) days from today in `BUSINESS_TIMEZONE`
2. THE Backend SHALL compute each Delivery_Date's Cutoff from the location's `cutoff_days_before` and `cutoff_time` in `BUSINESS_TIMEZONE`, and return it as an ISO-8601 timestamp with offset
3. THE Backend SHALL provide `GET /api/v1/delivery-locations/{id}/delivery-dates`, returning each upcoming Delivery_Date with its Cutoff, whether the Cutoff has passed, and the existing order id and status if there is one
4. IF a request uses a date that is not a Delivery_Date for that location, THEN THE Backend SHALL reject it with 400 `INVALID_DELIVERY_DATE` and a reason (`NOT_A_DELIVERY_DAY`, `SERVICE_EXCEPTION`, `OUTSIDE_HORIZON`, `IN_THE_PAST`)
5. THE Cutoff calculation SHALL handle daylight-saving changes correctly (cutoff stays at the local wall-clock time)

### Requirement 3: Draft orders

**User Story:** As an orderer, I want to build an order as a draft and change it until cutoff, so that I can prepare orders over time.

#### Acceptance Criteria

1. WHEN a user with `order:edit` posts a Delivery_Location and Delivery_Date to `POST /api/v1/orders`, THE Backend SHALL create a `DRAFT` Order with a unique readable `order_number` and optional initial lines
2. IF a non-cancelled Order already exists for that location and date, THEN THE Backend SHALL return 409 `ORDER_EXISTS` with the existing order's id
3. WHEN a user replaces a draft's lines via `PUT /api/v1/orders/{id}/lines`, THE Backend SHALL validate every line, remove lines with quantity 0, re-price lines from the current menu and recompute totals
4. IF a line's product is not on the location's menu or not available, THEN THE Backend SHALL reject the request with 400 `PRODUCT_NOT_ON_MENU` and list the SKUs
5. IF a line's quantity is negative, not an integer, below `min_qty` (when above 0) or above `max_qty`, THEN THE Backend SHALL reject the request with 400 `INVALID_QUANTITY` and list the lines and limits
6. EVERY change to an Order SHALL require the Order's current `version`; IF it doesn't match, THEN THE Backend SHALL return 409 `VERSION_CONFLICT` with the current version
7. IF the Cutoff has passed, THEN THE Backend SHALL reject any change to the draft with 409 `ORDER_CUTOFF_PASSED`
8. WHEN a user deletes a draft via `DELETE /api/v1/orders/{id}`, THE Backend SHALL remove it; IF the order is not a draft, THEN THE Backend SHALL return 409 `ORDER_NOT_DRAFT`
9. THE Backend SHALL allow `PATCH /api/v1/orders/{id}` to update the draft's notes (max 500 characters)

### Requirement 4: Suggested quantities

**User Story:** As an orderer, I want suggested quantities for every product, so that I can build orders fast and consistently.

#### Acceptance Criteria

1. THE Backend SHALL provide `GET /api/v1/delivery-locations/{id}/suggestions?delivery_date=`, returning a Suggestion for every available Menu_Item
2. THE Suggestion SHALL be the average quantity of that product over the location's last 4 `PLACED` orders for the same weekday within the last 8 weeks (a missing product counts as 0), rounded half up
3. IF the location has no qualifying history, THEN THE Suggestion SHALL be the Menu_Item's `par_qty`, or 0 if none
4. THE Suggestion SHALL be clamped to the Menu_Item's `min_qty`/`max_qty`, and SHALL include its `basis` (`history`, `par`, `none`) and the history quantities used
5. WHEN a user calls `POST /api/v1/orders/{id}/apply-suggestions`, THE Backend SHALL set the draft's lines to the Suggestions (non-zero only) and store each line's suggested quantity
6. THE Suggestion calculation SHALL be deterministic: the same data and date SHALL always give the same result

### Requirement 5: Copy from a previous order

**User Story:** As an orderer, I want to start from a previous order, so that repeat orders take seconds.

#### Acceptance Criteria

1. WHEN a user calls `POST /api/v1/orders/{id}/copy-from` with a `source_order_id` for the same location, THE Backend SHALL replace the draft's lines with the source order's lines at current menu prices
2. THE Backend SHALL skip source lines whose product is no longer on the menu or available, clamp quantities to current limits, and return what was skipped or changed
3. IF the source order belongs to another location or is outside the user's route scope, THEN THE Backend SHALL return 404

### Requirement 6: Place an order

**User Story:** As an orderer, I want to place a reviewed order, so that the commissary receives it through the event bus.

#### Acceptance Criteria

1. WHEN a user with `order:place` calls `POST /api/v1/orders/{id}/place` with the current `version`, THE Backend SHALL re-validate the order (Delivery_Date, Cutoff, at least one line, menu, quantities), re-price lines, set the status to `PLACED`, record `placed_by` and `placed_at`, and write an `OrderPlaced` Outbox_Event, **all in one database transaction**
2. IF any validation fails, THEN THE Backend SHALL leave the order unchanged, write no Outbox_Event and return the matching error code (`ORDER_EMPTY`, `ORDER_CUTOFF_PASSED`, `PRODUCT_NOT_ON_MENU`, `INVALID_QUANTITY`, `VERSION_CONFLICT`, `ORDER_NOT_DRAFT`)
3. IF re-pricing changed any line's price, THEN THE place response SHALL list the changed lines
4. THE Backend SHALL NOT call the Event_Bus inside the request; publishing SHALL be done only by the Publisher
5. WHEN placing succeeds, THE response SHALL include the order with `publish_status = PENDING`

### Requirement 7: Cancel a placed order

**User Story:** As an orderer, I want to cancel a placed order before cutoff, so that mistakes can be undone.

#### Acceptance Criteria

1. WHEN a user with `order:cancel` calls `POST /api/v1/orders/{id}/cancel` with a reason (3–200 characters) and the current `version`, before the Cutoff, THE Backend SHALL set the status to `CANCELLED`, record who and when, and write an `OrderCancelled` Outbox_Event in the same transaction
2. IF the Cutoff has passed, THEN THE Backend SHALL return 409 `ORDER_CUTOFF_PASSED`
3. IF the order is not `PLACED`, THEN THE Backend SHALL return 409 `ORDER_NOT_PLACED` (drafts are deleted, not cancelled)
4. WHEN an order is cancelled, THE system SHALL allow a new order for the same location and date

### Requirement 8: Event contract

**User Story:** As a downstream system owner, I want well-defined, versioned events, so that I can consume orders reliably.

#### Acceptance Criteria

1. THE system SHALL publish entries with `Source = "ordersense.orders"`, `DetailType` of `OrderPlaced` or `OrderCancelled`, and `EventBusName = EVENT_BUS_NAME`
2. THE event `Detail` SHALL contain `schema_version`, `event_id` (UUID, equal to the Outbox_Event id), `occurred_at`, `correlation_id` (request id) and a full order snapshot: order id and number, status, delivery date, location/route/account codes and names, who acted and from which source, totals, and lines with SKU, name, quantity, unit price and line amount
3. THE money values in events SHALL be decimal strings (e.g. `"12.50"`), not floats
4. THE `OrderCancelled` event SHALL also include the cancellation reason, time and user
5. THE event schemas SHALL be defined as Pydantic models and published as JSON Schema files in `docs/events/`
6. IF an event's `Detail` would exceed 256 KB, THEN THE system SHALL refuse to create it and fail the place/cancel request with 422 `EVENT_TOO_LARGE`
7. WHERE the same Outbox_Event is published more than once (retries), THE `event_id` SHALL stay the same, so that consumers can de-duplicate

### Requirement 9: Outbox publisher

**User Story:** As an operator, I want order events to reach the event bus reliably even if it's temporarily down, so that no placed order is lost.

#### Acceptance Criteria

1. THE Publisher SHALL run as the `worker` container, poll every `OUTBOX_POLL_SECONDS` (default 2), and claim up to 10 due `PENDING` Outbox_Events with `FOR UPDATE SKIP LOCKED`, so that several workers never publish the same row at the same time
2. THE Publisher SHALL publish the events for one order in creation order: it SHALL NOT publish an event while an older event for the same order is still unpublished
3. WHEN EventBridge accepts an entry, THE Publisher SHALL mark the Outbox_Event `PUBLISHED`, set `published_at`, and for `OrderPlaced` set the order's `published_at`
4. IF EventBridge rejects an entry or the call fails, THEN THE Publisher SHALL increase `attempts`, store the error and schedule a retry with exponential backoff and jitter (5 s base, 15 min max)
5. IF an Outbox_Event reaches `OUTBOX_MAX_ATTEMPTS` (default 8), THEN THE Publisher SHALL mark it `FAILED` and raise an `EVENT_PUBLISH_FAILED` alert
6. WHEN the worker receives SIGTERM, THE Publisher SHALL finish the current batch and exit cleanly
7. WHERE a user has `admin:events`, THE Backend SHALL provide `GET /api/v1/admin/events` (filter by status, type, order) and `POST /api/v1/admin/events/{id}/retry` (FAILED → PENDING, attempts reset)
8. THE order API SHALL expose `publish_status` (`NOT_APPLICABLE`, `PENDING`, `PUBLISHED`, `FAILED`) from the order's latest Outbox_Event

### Requirement 10: Local event bus

**User Story:** As a developer, I want a working event bus locally and a way to see published events, so that I can test end to end without AWS.

#### Acceptance Criteria

1. WHEN LocalStack starts, an init script SHALL create the Event_Bus, an SQS queue `ordersense-events-debug` and a rule that routes all `ordersense.orders` events to that queue
2. THE Backend and Publisher SHALL use `AWS_ENDPOINT_URL` when set, so that the same code targets LocalStack locally and AWS later
3. THE README SHALL show how to read published events from the debug queue
4. THE `ready` health check SHALL report whether the Event_Bus is reachable

### Requirement 11: Order list, details and timeline

**User Story:** As an orderer, I want to find orders and see their full history, so that I can answer "what was ordered, when and by whom".

#### Acceptance Criteria

1. THE Backend SHALL provide `GET /api/v1/orders` with filters `route_id`, `delivery_location_id`, `status`, `delivery_date_from`, `delivery_date_to`, `q` (order number or location name) and pagination, scoped to the user's routes
2. THE Backend SHALL provide `GET /api/v1/orders/{id}` with lines, totals, Cutoff, whether it is editable, `publish_status` and allowed actions for the current user (`can_edit`, `can_place`, `can_cancel`, `can_delete`)
3. THE Backend SHALL provide `GET /api/v1/orders/{id}/timeline`, built from audit events and Outbox_Events (created, lines changed, placed, published, cancelled, publish failed), each with time, user and source

### Requirement 12: Missing orders and insights

**User Story:** As an orderer or manager, I want to see which locations still need orders and how ordering is going, so that nothing is missed.

#### Acceptance Criteria

1. THE Backend SHALL provide `GET /api/v1/insights/missing-orders?delivery_date=` (permission `order:view`), listing in-scope locations that receive deliveries on that date and have no `PLACED` order, with whether a draft exists, the Cutoff and the time left
2. WHEN `delivery_date` is omitted, THE Backend SHALL use the next date on which any in-scope location receives a delivery
3. THE Backend SHALL provide `GET /api/v1/insights/summary?from=&to=` (permission `insights:view`): number of orders and amount by status, by route and by day, and the top 10 products by quantity
4. THE insights queries SHALL respect the user's route scope

### Requirement 13: Alerts

**User Story:** As an admin or orderer, I want to be told when an order could not be sent, so that it can be fixed before it matters.

#### Acceptance Criteria

1. THE system SHALL store alerts with type, severity, title, message, related entity, route and resolution details
2. WHEN an Outbox_Event becomes `FAILED`, THE system SHALL create one `EVENT_PUBLISH_FAILED` alert (severity `high`) for the order and its route
3. THE Backend SHALL provide `GET /api/v1/alerts` (unresolved by default, scoped to the user's routes; admins see all) and `POST /api/v1/alerts/{id}/resolve`
4. WHEN a failed event is retried and then published, THE system SHALL resolve its alert automatically

### Requirement 14: Audit trail

**User Story:** As a manager, I want every order action recorded with who did it and from where, so that I can trust the history.

#### Acceptance Criteria

1. THE system SHALL write an audit event for: order created, lines changed, suggestions applied, copied from another order, notes changed, placed, cancelled, draft deleted, event retried and alert resolved
2. EACH audit event SHALL record the user, the source (`ui`, `assistant`, `system`), the request id and a small `details` object (e.g. line changes as before/after quantities)
3. THE audit event SHALL be written in the same transaction as the change it describes

### Requirement 15: Ordering screens

**User Story:** As an orderer, I want clear screens for finding locations, building, placing and tracking orders, so that the daily work is quick.

#### Acceptance Criteria

1. THE Dashboard SHALL show missing orders for the next delivery date (with a date picker), my open drafts with their cutoffs, recent orders and unresolved alerts
2. THE Order Builder SHALL let the user pick a route, a location and a valid Delivery_Date (showing the Cutoff), then edit quantities in a menu grid with search, category filter, the suggested quantity column, min/max hints, and running totals
3. THE Order Builder SHALL offer "Apply suggestions", "Copy from previous order" and "Save draft", and SHALL warn before leaving with unsaved changes
4. WHEN a save fails with `VERSION_CONFLICT`, THE Frontend SHALL tell the user the order changed elsewhere (possibly by the assistant) and offer to reload it
5. THE Review step SHALL show the lines, totals, Cutoff and any validation problems, and place the order only after a confirmation dialog
6. THE Order Detail page SHALL show status, publish status (sending / sent / failed), lines, the timeline, and a Cancel action (with a reason) when allowed
7. THE Orders page SHALL list orders with the filters in Requirement 11.1
8. THE Admin → Events page SHALL list Outbox_Events with status filters and a Retry button for failed ones
9. EVERY action button SHALL be shown only when the API marks it allowed for the current user

### Requirement 16: Testing

**User Story:** As a developer, I want the ordering rules and event publishing covered by tests, so that changes can't silently break them.

#### Acceptance Criteria

1. THE unit tests SHALL cover Delivery_Date and Cutoff rules (including DST transitions and Service_Exceptions), line validation, Suggestion calculation and event payload building
2. THE integration tests SHALL cover every endpoint in this spec, including route scoping, version conflicts, cutoff enforcement and the one-order-per-location-and-date rule
3. THE integration tests SHALL check that placing an order writes the order change, the audit event and the Outbox_Event together, and that a failed placement writes none of them
4. THE Publisher tests SHALL cover success, partial batch failure, retry backoff, `FAILED` + alert after max attempts, per-order ordering, and two concurrent workers not double-publishing
5. AN end-to-end test SHALL place an order against LocalStack and read the matching event from the debug queue
