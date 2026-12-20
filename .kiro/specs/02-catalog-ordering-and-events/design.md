# Technical Design Document

## Overview

This design covers the catalog, delivery/cutoff rules, the order lifecycle, suggested quantities, event publishing through a transactional outbox to EventBridge, insights, alerts, the audit trail and the ordering screens.

### Key design decisions

1. **The event bus is the only way an order leaves OrderSense.** Placing or cancelling writes the order change and an outbox row in **one** transaction; the separate worker publishes to EventBridge. This avoids the dual-write problem: an order can never be "placed but not sent" or "sent but not placed". At worst it is placed and waiting to be sent, which the worker retries and alerts on.
2. **At-least-once delivery with a stable `event_id`.** Retries may publish the same event twice; consumers de-duplicate on `event_id`. Events for one order are published in order.
3. **One order per location per delivery date** (a partial unique index ignoring cancelled orders). Users edit the existing draft instead of creating duplicates, and the assistant can't create them either.
4. **Optimistic locking with `version`.** A user and the assistant may edit the same draft; a stale write gets `VERSION_CONFLICT` instead of silently overwriting.
5. **Rules in one place.** Delivery dates, cutoffs, validation and suggestions are pure functions in `app/services/ordering_rules.py`, unit-tested without a database and used by every service and agent tool.
6. **Prices are snapshots.** Lines store the unit price when saved and are re-priced at place time, so an event always carries the price that was actually ordered.

## Architecture

```
routers/catalog.py ─┐
routers/orders.py ──┼─► services/catalog.py, services/orders.py, services/suggestions.py,
routers/insights.py ┤         services/insights.py, services/alerts.py
routers/alerts.py ──┤                 │  uses
routers/admin_events.py               ├─► services/ordering_rules.py   (pure: dates, cutoffs, validation, suggestions math)
                                      ├─► crud/*                       (scoped queries)
                                      ├─► services/audit.py            (same transaction)
                                      └─► events/outbox.py ──► outbox_events (same transaction)

worker (python -m app.events.worker)
   loop: claim due outbox rows (SKIP LOCKED) ─► events/publisher.py (boto3 events.put_events) ─► EventBridge
          ├─ success → PUBLISHED, orders.published_at
          └─ failure → backoff / FAILED + alert
LocalStack: bus "ordersense-events" ─ rule "ordersense-all-events" ─► SQS "ordersense-events-debug"
```

## Data models (migrations `0002_catalog`, `0003_orders_events`)

### Catalog (`0002_catalog`)

```
accounts            (id PK, code unique, name, is_active)
routes              (existing from spec 01: id, code, name, is_active)
products            (id PK, sku unique, name, description, category, unit, allergens TEXT[],
                     shelf_life_days int, is_active, created_at, updated_at)
                     + GIN trigram index on name, btree on category
menus               (id PK, code unique, name, is_active)
menu_items          (id PK, menu_id FK, product_id FK, unit_price NUMERIC(12,2) >= 0,
                     min_qty int >= 0 null, max_qty int > 0 null, par_qty int >= 0 null,
                     is_available bool, UNIQUE(menu_id, product_id),
                     CHECK (min_qty IS NULL OR max_qty IS NULL OR min_qty <= max_qty))
delivery_locations  (id PK, code unique, name, account_id FK, route_id FK, menu_id FK,
                     address, delivery_notes, delivery_weekdays SMALLINT[] (ISO 1=Mon..7=Sun),
                     cutoff_days_before SMALLINT default 1, cutoff_time TIME default '14:00',
                     is_active, created_at, updated_at) + index(route_id)
service_exceptions  (id PK, delivery_location_id FK null (null = all locations), date, reason,
                     UNIQUE NULLS NOT DISTINCT (delivery_location_id, date))
```

### Orders, outbox, alerts (`0003_orders_events`)

```
orders        (id UUID PK, order_number unique (OS-YYYY-NNNNNN from sequence order_number_seq),
               delivery_location_id FK, delivery_date DATE, status VARCHAR CHECK IN (DRAFT, PLACED, CANCELLED),
               notes VARCHAR(500), total_quantity int, total_amount NUMERIC(12,2), currency CHAR(3) 'USD',
               version int NOT NULL default 1,
               created_by FK users, created_source, updated_by FK users,
               placed_by FK null, placed_at null, published_at null,
               cancelled_by FK null, cancelled_at null, cancel_reason null,
               created_at, updated_at)
               + UNIQUE INDEX ux_orders_location_date_active ON (delivery_location_id, delivery_date) WHERE status <> 'CANCELLED'
               + index(status, delivery_date)
order_lines   (id PK, order_id FK ON DELETE CASCADE, product_id FK, quantity int > 0,
               unit_price NUMERIC(12,2), line_amount NUMERIC(12,2), suggested_qty int null,
               UNIQUE(order_id, product_id))
outbox_events (id UUID PK (= event_id), aggregate_type 'order', aggregate_id UUID, event_type,
               payload JSONB, status CHECK IN (PENDING, PUBLISHED, FAILED), attempts int default 0,
               next_attempt_at timestamptz default now(), last_error text null,
               request_id, created_at, published_at null)
               + index(status, next_attempt_at) + index(aggregate_id, created_at)
alerts        (id PK, type, severity CHECK IN (low, medium, high), title, message,
               entity_type, entity_id, route_id FK null, created_at,
               resolved_at null, resolved_by FK null, resolution_note null)
               + UNIQUE INDEX ON (type, entity_id) WHERE resolved_at IS NULL     -- one open alert per thing
```

`order_number_seq` is a Postgres sequence created in the migration; numbers are formatted in the service.

## Business rules (`app/services/ordering_rules.py`, pure functions)

```python
def delivery_dates(location, exceptions: set[date], today: date, horizon_days: int) -> list[date]
def cutoff_at(location, delivery_date: date, tz: ZoneInfo) -> datetime
    # datetime.combine(delivery_date - timedelta(days=location.cutoff_days_before), location.cutoff_time, tzinfo=tz)
    # ZoneInfo makes the wall-clock time stable across DST; stored/returned with offset
def check_delivery_date(location, d, exceptions, now, horizon_days) -> None   # raises InvalidDeliveryDateError(reason)
def check_before_cutoff(location, d, now, tz) -> None                          # raises CutoffPassedError
def validate_lines(lines: list[LineInput], menu: dict[product_id, MenuItem]) -> list[ValidatedLine]
    # drops qty 0; collects ALL problems, then raises one error listing them
def suggest(menu_items, history: dict[product_id, list[int]], basis_count: int) -> list[Suggestion]
    # history = quantities from the last ≤4 PLACED orders, same weekday, last 8 weeks (0 if product missing in an order)
    # value = round_half_up(mean(history)) if history else (par_qty or 0); clamp to [min_qty or 0, max_qty or ∞]
```

`now` and `today` are always passed in (never read inside), so the rules are deterministic and easy to test. The services get them from `core/time.py::now()`, which tests can freeze.

## Services

All write services: `async def x(session, actor: CurrentUser, source: Source, ...)`. They open the transaction, load the order `FOR UPDATE`, check permission + scope + version + status + cutoff, change it, bump `version`, write audit, write the outbox row if needed, and commit.

| Service | Function | Notes |
|---|---|---|
| `catalog` | `list_routes`, `list_locations`, `get_location`, `get_menu(location_id, q, category)`, `list_delivery_dates(location_id)` | Scoped reads |
| `orders` | `create_draft`, `replace_lines`, `update_notes`, `delete_draft`, `apply_suggestions`, `copy_from`, `place`, `cancel`, `get`, `list`, `timeline` | |
| `suggestions` | `get_suggestions(location_id, delivery_date)` | Loads history with one query, then calls `ordering_rules.suggest` |
| `insights` | `missing_orders(date)`, `summary(from, to)` | Scoped aggregate SQL |
| `alerts` | `raise_alert`, `resolve`, `list` | Upsert on the open-alert unique index |

`orders.place` returns `PlaceResult(order, repriced_lines)`. `get` returns `allowed_actions`, computed from permission, status, cutoff and scope, so the UI and the assistant ask the same question the same way.

## Event contract (`app/events/contracts.py`)

```python
class LocationRef(BaseModel):  id: int; code: str; name: str
class EventLine(BaseModel):     sku: str; product_name: str; quantity: int; unit_price: Decimal; line_amount: Decimal
class OrderSnapshot(BaseModel):
    order_id: UUID; order_number: str; status: str; delivery_date: date; currency: str
    delivery_location: LocationRef; route: LocationRef; account: LocationRef
    total_quantity: int; total_amount: Decimal; notes: str | None
    placed_at: datetime | None; placed_by: UserRef | None; source: Literal["ui", "assistant", "system"]
    lines: list[EventLine]
class Cancellation(BaseModel): reason: str; cancelled_at: datetime; cancelled_by: UserRef
class OrderEventDetail(BaseModel):
    schema_version: Literal["1.0"]; event_id: UUID; occurred_at: datetime; correlation_id: str | None
    order: OrderSnapshot; cancellation: Cancellation | None = None
    model_config = ConfigDict(json_encoders=...)   # Decimal → "12.50"
```

PutEvents entry:

```json
{
  "Source": "ordersense.orders",
  "DetailType": "OrderPlaced",
  "EventBusName": "ordersense-events",
  "Time": "<occurred_at>",
  "Detail": "<OrderEventDetail JSON>"
}
```

- `events/outbox.py::enqueue(session, event_type, order_snapshot, cancellation=None)` builds the detail, checks the 256 KB limit and inserts the row.
- JSON Schemas (in `backend/docs/events/`, so the backend container and its tests can read them): a test generates `docs/events/order-placed.v1.json` and `order-cancelled.v1.json` from `OrderEventDetail.model_json_schema()` and fails if the committed files are out of date.

## Publisher (`app/events/worker.py`, `app/events/publisher.py`)

```python
class EventPublisher(Protocol):
    async def publish(self, entries: list[OutboxEvent]) -> list[PublishResult]   # result per entry: ok | error

class EventBridgePublisher(EventPublisher):   # boto3 client("events", endpoint_url=settings.aws_endpoint_url)
    # boto3 is sync → run in a thread (asyncio.to_thread); maps FailedEntryCount / Entries[i].ErrorCode per entry
class FakePublisher(EventPublisher): ...     # tests
```

Claim query (one transaction per batch):

```sql
SELECT * FROM outbox_events e
WHERE e.status = 'PENDING' AND e.next_attempt_at <= now()
  AND NOT EXISTS (SELECT 1 FROM outbox_events o
                  WHERE o.aggregate_id = e.aggregate_id AND o.status <> 'PUBLISHED'
                    AND o.created_at < e.created_at)
ORDER BY e.created_at
LIMIT 10
FOR UPDATE SKIP LOCKED;
```

- Success → `PUBLISHED`, `published_at = now()`. For `OrderPlaced`, also `orders.published_at`. Then auto-resolve an open `EVENT_PUBLISH_FAILED` alert for that order.
- Failure → `attempts += 1`, `last_error`, `next_attempt_at = now() + min(5s·2^(attempts-1), 15min) ± 20% jitter`. At `OUTBOX_MAX_ATTEMPTS` → `FAILED` + `alerts.raise_alert(EVENT_PUBLISH_FAILED, high, route of the order)`.
- The worker holds the row locks only while calling PutEvents (one call per batch, ≤10 entries; EventBridge's per-call limit).
- Graceful shutdown: SIGTERM sets a flag; the loop exits after the current batch.
- The worker uses its own `DatabaseSessionManager(application_name="ordersense-worker")`.

`publish_status` for an order = the status of its latest outbox row (`NOT_APPLICABLE` if none).

## Local event bus (`docker/localstack/init/ready.d/01-eventbridge.sh`)

```bash
awslocal events create-event-bus --name ordersense-events
awslocal sqs create-queue --queue-name ordersense-events-debug
QUEUE_ARN=$(awslocal sqs get-queue-attributes --queue-url http://localhost:4566/000000000000/ordersense-events-debug \
            --attribute-names QueueArn --query Attributes.QueueArn --output text)
awslocal events put-rule --name ordersense-all-events --event-bus-name ordersense-events \
         --event-pattern '{"source":["ordersense.orders"]}'
awslocal events put-targets --rule ordersense-all-events --event-bus-name ordersense-events \
         --targets "Id"="debug-queue","Arn"="$QUEUE_ARN"
```

The script is idempotent (ignores "already exists"). The ready check calls `events.describe_event_bus(Name=EVENT_BUS_NAME)`.

## API summary

| Method | Path | Permission |
|---|---|---|
| GET | `/api/v1/routes`, `/api/v1/delivery-locations`, `/api/v1/delivery-locations/{id}` | `catalog:view` |
| GET | `/api/v1/delivery-locations/{id}/menu?q=&category=` | `catalog:view` |
| GET | `/api/v1/delivery-locations/{id}/delivery-dates` | `catalog:view` |
| GET | `/api/v1/delivery-locations/{id}/suggestions?delivery_date=` | `order:view` |
| GET | `/api/v1/orders`, `/api/v1/orders/{id}`, `/api/v1/orders/{id}/timeline` | `order:view` |
| POST | `/api/v1/orders` | `order:edit` |
| PUT | `/api/v1/orders/{id}/lines` `{version, lines:[{product_id|sku, quantity}]}` | `order:edit` |
| PATCH | `/api/v1/orders/{id}` `{version, notes}` | `order:edit` |
| POST | `/api/v1/orders/{id}/apply-suggestions` `{version}` | `order:edit` |
| POST | `/api/v1/orders/{id}/copy-from` `{version, source_order_id}` | `order:edit` |
| DELETE | `/api/v1/orders/{id}?version=` | `order:edit` |
| POST | `/api/v1/orders/{id}/place` `{version}` | `order:place` |
| POST | `/api/v1/orders/{id}/cancel` `{version, reason}` | `order:cancel` |
| GET | `/api/v1/insights/missing-orders?delivery_date=` | `order:view` |
| GET | `/api/v1/insights/summary?from=&to=` | `insights:view` |
| GET / POST | `/api/v1/alerts`, `/api/v1/alerts/{id}/resolve` | `order:view` (scoped) |
| GET / POST | `/api/v1/admin/events`, `/api/v1/admin/events/{id}/retry` | `admin:events` |

Lines accept `product_id` or `sku` (the assistant works with SKUs).

## Error codes

| Code | Status | When |
|---|---|---|
| `INVALID_DELIVERY_DATE` | 400 | Not a delivery date (`details.reason`) |
| `PRODUCT_NOT_ON_MENU` | 400 | `details.skus` |
| `INVALID_QUANTITY` | 400 | `details.lines: [{sku, quantity, min_qty, max_qty}]` |
| `ORDER_EXISTS` | 409 | `details.order_id` |
| `VERSION_CONFLICT` | 409 | `details.current_version` |
| `ORDER_CUTOFF_PASSED` | 409 | `details.cutoff_at` |
| `ORDER_NOT_DRAFT` / `ORDER_NOT_PLACED` | 409 | |
| `ORDER_EMPTY` | 400 | Place with no lines |
| `EVENT_TOO_LARGE` | 422 | |

## Frontend design

| Route | Screen | Main parts |
|---|---|---|
| `/` | Dashboard | `MissingOrdersCard` (date picker), `MyDraftsCard`, `RecentOrdersCard`, `AlertsCard` |
| `/orders/new` | Order Builder: step 1 | Route → location → delivery date (calendar showing valid dates and cutoffs; existing order links) |
| `/orders/:id/edit` | Order Builder: step 2 | `MenuGrid` (a plain MUI table rather than DataGrid, which is a separate package the grid did not need: product, category, price, suggested, qty input, line total), search, category chips, totals bar, Apply suggestions, Copy from previous (dialog listing recent orders), Save, Review |
| `/orders/:id/review` | Review | Summary, validation messages, Place (confirm dialog) |
| `/orders/:id` | Order Detail | Status + publish-status chip, lines, timeline, Cancel (reason dialog) |
| `/orders` | Orders | Filters + paginated table |
| `/admin/events` | Event outbox | Status filter, payload viewer, Retry |

- Redux slices: `catalogSlice` (routes, locations cache), `orderEditorSlice` (lines, version, dirty flag).
- The editor keeps a local copy; Save sends `PUT /lines` with `version`. On `VERSION_CONFLICT` it shows "This order was changed elsewhere (maybe by the assistant). Reload?".
- Publish status polls `GET /orders/{id}` every 3 s while `PENDING` (stops after 2 minutes).
- `useBlocker` prompt for unsaved changes.

## Testing strategy

- **Unit:** `ordering_rules` with table-driven cases: weekdays, exceptions, horizon edges, cutoff around DST (March and November), validation messages, suggestion rounding and clamping. Event payload building and the size limit. Publisher retry math.
- **Integration:** every endpoint with an orderer in scope, an orderer out of scope (404), a manager and an admin. Transaction atomicity: patch `outbox.enqueue` to raise → no order change and no audit row. Unique-active-order race: two concurrent `create_draft` calls → one 409.
- **Publisher:** `FakePublisher` scripted with successes and failures. Claim query with two concurrent sessions → disjoint rows. Per-order ordering (a cancelled event waits for its placed event).
- **End to end (marked `e2e`, needs LocalStack):** place via API → run one worker iteration → receive from `ordersense-events-debug` → compare `detail.event_id` and the order snapshot.
- **Frontend:** Order Builder (edit, totals, conflict dialog), Review/Place confirm, Order Detail cancel, with MSW.
