"""Fixed reference data for roles and permissions (inserted by migration 0001)."""

PERMISSIONS: dict[str, str] = {
    "catalog:view": "View routes, locations and menus",
    "order:view": "View orders",
    "order:edit": "Create and edit draft orders",
    "order:place": "Place orders",
    "order:cancel": "Cancel placed orders",
    "insights:view": "View ordering insights",
    "assistant:use": "Use the ordering assistant",
    "admin:users": "Manage users, roles and route access",
    "admin:knowledge": "Manage the assistant knowledge base",
    "admin:events": "Monitor event publishing",
    "admin:assistant": "Review assistant turns, traces and feedback",
}

_ORDERER = ["catalog:view", "order:view", "order:edit", "order:place", "order:cancel", "assistant:use"]

ROLES: dict[str, tuple[str, list[str]]] = {
    "orderer": ("Orderer", _ORDERER),
    "manager": ("Manager", [*_ORDERER, "insights:view"]),
    "admin": ("Admin", list(PERMISSIONS)),
}
