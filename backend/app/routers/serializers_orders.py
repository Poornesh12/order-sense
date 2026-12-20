"""Response shapes for catalog and orders (plain dicts; the envelope encodes dates/decimals)."""

from app.models import DeliveryLocation, MenuItem, Order, OutboxEvent
from app.services.orders import OrderView


def ref(obj) -> dict:
    return {"id": obj.id, "code": obj.code, "name": obj.name}


def location_out(loc: DeliveryLocation) -> dict:
    return {
        "id": loc.id,
        "code": loc.code,
        "name": loc.name,
        "address": loc.address,
        "delivery_notes": loc.delivery_notes,
        "route": ref(loc.route),
        "account": ref(loc.account),
        "menu": ref(loc.menu),
        "delivery_weekdays": sorted(loc.delivery_weekdays),
        "cutoff_days_before": loc.cutoff_days_before,
        "cutoff_time": loc.cutoff_time.strftime("%H:%M"),
    }


def menu_item_out(item: MenuItem) -> dict:
    p = item.product
    return {
        "product_id": p.id,
        "sku": p.sku,
        "name": p.name,
        "description": p.description,
        "category": p.category,
        "unit": p.unit,
        "allergens": p.allergens,
        "unit_price": f"{item.unit_price:.2f}",
        "min_qty": item.min_qty,
        "max_qty": item.max_qty,
        "par_qty": item.par_qty,
        "is_available": item.is_available,
    }


def order_summary(v: OrderView) -> dict:
    o: Order = v.order
    return {
        "id": str(o.id),
        "order_number": o.order_number,
        "status": o.status,
        "delivery_date": o.delivery_date,
        "delivery_location": {"id": o.location.id, "code": o.location.code, "name": o.location.name},
        "route": ref(o.location.route),
        "total_quantity": o.total_quantity,
        "total_amount": f"{o.total_amount:.2f}",
        "line_count": len(o.lines),
        "version": o.version,
        "cutoff_at": v.cutoff_at,
        "cutoff_passed": v.cutoff_passed,
        "publish_status": v.publish_status,
        "created_by": o.creator.full_name,
        "created_source": o.created_source,
        "updated_at": o.updated_at,
        "placed_at": o.placed_at,
    }


def order_out(v: OrderView) -> dict:
    o: Order = v.order
    return {
        **order_summary(v),
        "notes": o.notes,
        "currency": o.currency,
        "account": ref(o.location.account),
        "lines": [
            {
                "product_id": line.product_id,
                "sku": line.product.sku,
                "name": line.product.name,
                "category": line.product.category,
                "unit": line.product.unit,
                "quantity": line.quantity,
                "unit_price": f"{line.unit_price:.2f}",
                "line_amount": f"{line.line_amount:.2f}",
                "suggested_qty": line.suggested_qty,
            }
            for line in sorted(o.lines, key=lambda x: (x.product.category, x.product.name))
        ],
        "placed_by": o.placer.full_name if o.placer else None,
        "placed_source": o.placed_source,
        "published_at": o.published_at,
        "cancelled_at": o.cancelled_at,
        "cancelled_by": o.canceller.full_name if o.canceller else None,
        "cancel_reason": o.cancel_reason,
        "created_at": o.created_at,
        "allowed_actions": {
            "can_edit": v.allowed.can_edit,
            "can_place": v.allowed.can_place,
            "can_cancel": v.allowed.can_cancel,
            "can_delete": v.allowed.can_delete,
        },
    }


def outbox_out(e: OutboxEvent, include_payload: bool = False) -> dict:
    order = e.payload.get("order", {})
    out = {
        "id": str(e.id),
        "event_type": e.event_type,
        "status": e.status,
        "attempts": e.attempts,
        "last_error": e.last_error,
        "order_id": str(e.aggregate_id),
        "order_number": order.get("order_number"),
        "location": (order.get("delivery_location") or {}).get("name"),
        "created_at": e.created_at,
        "next_attempt_at": e.next_attempt_at,
        "published_at": e.published_at,
    }
    if include_payload:
        out["payload"] = e.payload
    return out
