"""Spec 05: Autopilot delegations, inbound events, product unavailability, notifications, memories and
personal access tokens."""

import uuid
from datetime import date, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.assistant import EMBEDDING_DIM
from app.models.base import Base

TRIGGERS = ("CUTOFF_APPROACHING", "PRODUCT_UNAVAILABLE")


class AutopilotDelegation(Base):
    """A user's opt-in that lets Autopilot act as them on some routes. One active row per user."""

    __tablename__ = "autopilot_delegations"
    __table_args__ = (
        Index(
            "ux_autopilot_delegations_active",
            "user_id",
            unique=True,
            postgresql_where=sql_text("revoked_at IS NULL"),
        ),
        CheckConstraint("lead_hours BETWEEN 1 AND 12", name="lead_hours_valid"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    route_ids: Mapped[list[int]] = mapped_column(ARRAY(Integer))
    triggers: Mapped[list[str]] = mapped_column(ARRAY(Text))
    lead_hours: Mapped[int] = mapped_column(Integer, default=3, server_default="3")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class InboundEvent(Base):
    __tablename__ = "inbound_events"
    __table_args__ = (
        CheckConstraint("status IN ('RECEIVED', 'PROCESSED', 'REJECTED', 'FAILED')", name="status_valid"),
        Index("ix_inbound_events_status_received", "status", "received_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)  # the event's own id
    source: Mapped[str] = mapped_column(String(128))
    detail_type: Mapped[str] = mapped_column(String(128))
    payload: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16), default="RECEIVED", server_default="RECEIVED")
    error: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProductUnavailability(Base):
    """Production can't make a product on these dates (inclusive); ordering services reject it."""

    __tablename__ = "product_unavailability"
    __table_args__ = (
        CheckConstraint("from_date <= to_date", name="dates_valid"),
        Index("ix_product_unavailability_dates", "from_date", "to_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"))
    from_date: Mapped[date] = mapped_column(Date)
    to_date: Mapped[date] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(String(300), default="", server_default="")
    inbound_event_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("inbound_events.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_user_read_created", "user_id", "read_at", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    type: Mapped[str] = mapped_column(String(48))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="", server_default="")
    link: Mapped[str | None] = mapped_column(String(300))
    dedupe_key: Mapped[str | None] = mapped_column(String(160), unique=True)  # e.g. reminder per action
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AssistantMemory(Base):
    __tablename__ = "assistant_memories"
    __table_args__ = (
        CheckConstraint("scope IN ('user', 'location')", name="scope_valid"),
        CheckConstraint("created_by IN ('user_request', 'assistant_suggestion')", name="created_by_valid"),
        CheckConstraint("(scope = 'location') = (location_id IS NOT NULL)", name="location_matches_scope"),
        Index(
            "ix_assistant_memories_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_assistant_memories_user", "user_id", "deleted_at"),
        Index("ix_assistant_memories_location", "location_id", "deleted_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    scope: Mapped[str] = mapped_column(String(16))
    location_id: Mapped[int | None] = mapped_column(ForeignKey("delivery_locations.id", ondelete="CASCADE"))
    text: Mapped[str] = mapped_column(String(300))
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    created_by: Mapped[str] = mapped_column(String(24), default="user_request", server_default="user_request")
    source_message_id: Mapped[int | None] = mapped_column(
        ForeignKey("assistant_messages.id", ondelete="SET NULL")
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PersonalAccessToken(Base):
    __tablename__ = "personal_access_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(80))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    prefix: Mapped[str] = mapped_column(String(8))
    permissions: Mapped[list[str]] = mapped_column(ARRAY(Text))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


__all__ = [
    "TRIGGERS",
    "AssistantMemory",
    "AutopilotDelegation",
    "InboundEvent",
    "Notification",
    "PersonalAccessToken",
    "ProductUnavailability",
]
