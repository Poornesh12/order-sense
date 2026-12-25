"""autonomy, memory, mcp: batch/proposal actions, autopilot delegations, inbound events, product
unavailability, notifications, memories, personal access tokens, turn/conversation kinds

Revision ID: 0006_autonomy_memory_mcp
Revises: 0005_agent_ops
Create Date: 2026-12-25 06:04:30.983910
"""

from collections.abc import Sequence

import pgvector.sqlalchemy
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_autonomy_memory_mcp"
down_revision: str | None = "0005_agent_ops"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_TYPES = "action_type IN ('PLACE_ORDER', 'CANCEL_ORDER')"
NEW_TYPES = "action_type IN ('PLACE_ORDER', 'CANCEL_ORDER', 'PLACE_ORDERS', 'UPDATE_DRAFT')"
OLD_STATUSES = "status IN ('PENDING', 'CONFIRMED', 'REJECTED', 'EXPIRED', 'STALE', 'FAILED')"
NEW_STATUSES = "status IN ('PENDING', 'CONFIRMED', 'REJECTED', 'EXPIRED', 'STALE', 'FAILED', 'PARTIAL')"


def upgrade() -> None:
    op.create_table(
        "inbound_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("source", sa.String(length=128), nullable=False),
        sa.Column("detail_type", sa.String(length=128), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="RECEIVED", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('RECEIVED', 'PROCESSED', 'REJECTED', 'FAILED')",
            name=op.f("ck_inbound_events_status_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inbound_events")),
    )
    op.create_index(
        "ix_inbound_events_status_received", "inbound_events", ["status", "received_at"], unique=False
    )
    op.create_table(
        "product_unavailability",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("from_date", sa.Date(), nullable=False),
        sa.Column("to_date", sa.Date(), nullable=False),
        sa.Column("reason", sa.String(length=300), server_default="", nullable=False),
        sa.Column("inbound_event_id", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("from_date <= to_date", name=op.f("ck_product_unavailability_dates_valid")),
        sa.ForeignKeyConstraint(
            ["inbound_event_id"],
            ["inbound_events.id"],
            name=op.f("fk_product_unavailability_inbound_event_id_inbound_events"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_product_unavailability_product_id_products"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_unavailability")),
    )
    op.create_index(
        "ix_product_unavailability_dates", "product_unavailability", ["from_date", "to_date"], unique=False
    )
    op.create_table(
        "autopilot_delegations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("route_ids", postgresql.ARRAY(sa.Integer()), nullable=False),
        sa.Column("triggers", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("lead_hours", sa.Integer(), server_default="3", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "lead_hours BETWEEN 1 AND 12", name=op.f("ck_autopilot_delegations_lead_hours_valid")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_autopilot_delegations_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_autopilot_delegations")),
    )
    op.create_index(
        "ux_autopilot_delegations_active",
        "autopilot_delegations",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_table(
        "notifications",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(length=48), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), server_default="", nullable=False),
        sa.Column("link", sa.String(length=300), nullable=True),
        sa.Column("dedupe_key", sa.String(length=160), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_notifications_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
        sa.UniqueConstraint("dedupe_key", name=op.f("uq_notifications_dedupe_key")),
    )
    op.create_index(
        "ix_notifications_user_read_created",
        "notifications",
        ["user_id", "read_at", "created_at"],
        unique=False,
    )
    op.create_table(
        "personal_access_tokens",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("prefix", sa.String(length=8), nullable=False),
        sa.Column("permissions", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_personal_access_tokens_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_personal_access_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_personal_access_tokens_token_hash")),
    )
    op.create_table(
        "assistant_memories",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("scope", sa.String(length=16), nullable=False),
        sa.Column("location_id", sa.Integer(), nullable=True),
        sa.Column("text", sa.String(length=300), nullable=False),
        sa.Column("embedding", pgvector.sqlalchemy.vector.VECTOR(dim=768), nullable=True),
        sa.Column("created_by", sa.String(length=24), server_default="user_request", nullable=False),
        sa.Column("source_message_id", sa.BigInteger(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(scope = 'location') = (location_id IS NOT NULL)",
            name=op.f("ck_assistant_memories_location_matches_scope"),
        ),
        sa.CheckConstraint(
            "created_by IN ('user_request', 'assistant_suggestion')",
            name=op.f("ck_assistant_memories_created_by_valid"),
        ),
        sa.CheckConstraint("scope IN ('user', 'location')", name=op.f("ck_assistant_memories_scope_valid")),
        sa.ForeignKeyConstraint(
            ["location_id"],
            ["delivery_locations.id"],
            name=op.f("fk_assistant_memories_location_id_delivery_locations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_message_id"],
            ["assistant_messages.id"],
            name=op.f("fk_assistant_memories_source_message_id_assistant_messages"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_assistant_memories_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_assistant_memories")),
    )
    op.create_index(
        "ix_assistant_memories_embedding",
        "assistant_memories",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index(
        "ix_assistant_memories_location", "assistant_memories", ["location_id", "deleted_at"], unique=False
    )
    op.create_index(
        "ix_assistant_memories_user", "assistant_memories", ["user_id", "deleted_at"], unique=False
    )
    op.add_column(
        "assistant_conversations",
        sa.Column("kind", sa.String(length=16), server_default="chat", nullable=False),
    )
    op.add_column(
        "assistant_pending_actions",
        sa.Column("items", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "assistant_pending_actions", sa.Column("created_by_trigger", sa.String(length=32), nullable=True)
    )
    op.alter_column("assistant_pending_actions", "order_id", existing_type=sa.UUID(), nullable=True)
    op.alter_column("assistant_pending_actions", "order_version", existing_type=sa.INTEGER(), nullable=True)
    op.add_column(
        "assistant_turns", sa.Column("kind", sa.String(length=16), server_default="chat", nullable=False)
    )
    op.add_column("assistant_turns", sa.Column("subagent_name", sa.String(length=64), nullable=True))
    op.add_column("assistant_turns", sa.Column("idempotency_key", sa.String(length=128), nullable=True))
    op.create_unique_constraint(
        op.f("uq_assistant_turns_idempotency_key"), "assistant_turns", ["idempotency_key"]
    )
    op.add_column(
        "orders", sa.Column("created_by_autopilot", sa.Boolean(), server_default="false", nullable=False)
    )

    # The busy lock (one RUNNING turn per conversation) doesn't apply to sub-agent turns.
    op.drop_index("ux_assistant_turns_running", table_name="assistant_turns")
    op.create_index(
        "ux_assistant_turns_running",
        "assistant_turns",
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text("status = 'RUNNING' AND parent_turn_id IS NULL"),
    )

    # Check constraints (autogenerate doesn't compare them).
    op.create_check_constraint(
        op.f("ck_assistant_conversations_kind_valid"),
        "assistant_conversations",
        "kind IN ('chat', 'autopilot')",
    )
    op.create_check_constraint(
        op.f("ck_assistant_turns_kind_valid"),
        "assistant_turns",
        "kind IN ('chat', 'subagent', 'autopilot', 'mcp')",
    )
    op.drop_constraint(
        op.f("ck_assistant_pending_actions_action_type_valid"), "assistant_pending_actions", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_assistant_pending_actions_action_type_valid"), "assistant_pending_actions", NEW_TYPES
    )
    op.drop_constraint(
        op.f("ck_assistant_pending_actions_status_valid"), "assistant_pending_actions", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_assistant_pending_actions_status_valid"), "assistant_pending_actions", NEW_STATUSES
    )


def downgrade() -> None:
    op.execute("DELETE FROM assistant_pending_actions WHERE action_type IN ('PLACE_ORDERS', 'UPDATE_DRAFT')")
    op.execute("UPDATE assistant_pending_actions SET status = 'FAILED' WHERE status = 'PARTIAL'")
    op.drop_constraint(
        op.f("ck_assistant_pending_actions_status_valid"), "assistant_pending_actions", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_assistant_pending_actions_status_valid"), "assistant_pending_actions", OLD_STATUSES
    )
    op.drop_constraint(
        op.f("ck_assistant_pending_actions_action_type_valid"), "assistant_pending_actions", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_assistant_pending_actions_action_type_valid"), "assistant_pending_actions", OLD_TYPES
    )
    op.drop_constraint(op.f("ck_assistant_turns_kind_valid"), "assistant_turns", type_="check")
    op.drop_constraint(
        op.f("ck_assistant_conversations_kind_valid"), "assistant_conversations", type_="check"
    )
    op.drop_index("ux_assistant_turns_running", table_name="assistant_turns")
    op.create_index(
        "ux_assistant_turns_running",
        "assistant_turns",
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text("status = 'RUNNING'"),
    )
    op.drop_column("orders", "created_by_autopilot")
    op.drop_constraint(op.f("uq_assistant_turns_idempotency_key"), "assistant_turns", type_="unique")
    op.drop_column("assistant_turns", "idempotency_key")
    op.drop_column("assistant_turns", "subagent_name")
    op.drop_column("assistant_turns", "kind")
    op.alter_column("assistant_pending_actions", "order_version", existing_type=sa.INTEGER(), nullable=False)
    op.alter_column("assistant_pending_actions", "order_id", existing_type=sa.UUID(), nullable=False)
    op.drop_column("assistant_pending_actions", "created_by_trigger")
    op.drop_column("assistant_pending_actions", "items")
    op.drop_column("assistant_conversations", "kind")
    op.drop_index("ix_assistant_memories_user", table_name="assistant_memories")
    op.drop_index("ix_assistant_memories_location", table_name="assistant_memories")
    op.drop_index(
        "ix_assistant_memories_embedding",
        table_name="assistant_memories",
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.drop_table("assistant_memories")
    op.drop_table("personal_access_tokens")
    op.drop_index("ix_notifications_user_read_created", table_name="notifications")
    op.drop_table("notifications")
    op.drop_index(
        "ux_autopilot_delegations_active",
        table_name="autopilot_delegations",
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.drop_table("autopilot_delegations")
    op.drop_index("ix_product_unavailability_dates", table_name="product_unavailability")
    op.drop_table("product_unavailability")
    op.drop_index("ix_inbound_events_status_received", table_name="inbound_events")
    op.drop_table("inbound_events")
