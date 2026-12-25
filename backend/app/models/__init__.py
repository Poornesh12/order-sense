"""Importing this package registers every model on Base.metadata (used by Alembic autogenerate)."""

from app.models.assistant import (
    AssistantConversation,
    AssistantFeedback,
    AssistantMessage,
    AssistantPendingAction,
    AssistantTurn,
    KnowledgeChunk,
    KnowledgeDocument,
)
from app.models.audit import AuditEvent
from app.models.auth import (
    LoginAttempt,
    Permission,
    RefreshToken,
    Role,
    Route,
    User,
    role_permissions,
    user_route_access,
)
from app.models.autonomy import (
    AssistantMemory,
    AutopilotDelegation,
    InboundEvent,
    Notification,
    PersonalAccessToken,
    ProductUnavailability,
)
from app.models.base import Base
from app.models.catalog import Account, DeliveryLocation, Menu, MenuItem, Product, ServiceException
from app.models.orders import ORDER_NUMBER_SEQ, Alert, Order, OrderLine, OutboxEvent

__all__ = [
    "ORDER_NUMBER_SEQ",
    "Account",
    "Alert",
    "AssistantConversation",
    "AssistantFeedback",
    "AssistantMemory",
    "AssistantMessage",
    "AssistantPendingAction",
    "AssistantTurn",
    "AuditEvent",
    "AutopilotDelegation",
    "Base",
    "DeliveryLocation",
    "InboundEvent",
    "KnowledgeChunk",
    "KnowledgeDocument",
    "LoginAttempt",
    "Menu",
    "MenuItem",
    "Notification",
    "Order",
    "OrderLine",
    "OutboxEvent",
    "Permission",
    "PersonalAccessToken",
    "Product",
    "ProductUnavailability",
    "RefreshToken",
    "Role",
    "Route",
    "ServiceException",
    "User",
    "role_permissions",
    "user_route_access",
]
