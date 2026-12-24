"""agent ops: turn statuses/versioning/cancellation, per-step timing, feedback, admin:assistant

Revision ID: 0005_agent_ops
Revises: 0004_assistant_and_knowledge
Create Date: 2026-12-24 15:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_agent_ops"
down_revision: str | None = "0004_assistant_and_knowledge"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_STATUSES = "status IN ('RUNNING', 'COMPLETED', 'STEP_LIMIT', 'FAILED')"
NEW_STATUSES = "status IN ('RUNNING', 'COMPLETED', 'STEP_LIMIT', 'FAILED', 'CANCELLED', 'BUDGET_EXCEEDED')"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_assistant_turns_status_valid"), "assistant_turns", type_="check")
    op.create_check_constraint(op.f("ck_assistant_turns_status_valid"), "assistant_turns", NEW_STATUSES)
    op.add_column("assistant_turns", sa.Column("parent_turn_id", sa.UUID(), nullable=True))
    op.add_column("assistant_turns", sa.Column("toolset_version", sa.String(length=16), nullable=True))
    op.add_column("assistant_turns", sa.Column("duration_ms", sa.Integer(), nullable=True))
    op.add_column(
        "assistant_turns", sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_foreign_key(
        op.f("fk_assistant_turns_parent_turn_id_assistant_turns"),
        "assistant_turns",
        "assistant_turns",
        ["parent_turn_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("assistant_messages", sa.Column("step", sa.Integer(), nullable=True))
    op.add_column("assistant_messages", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "assistant_feedback",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("rating", sa.String(length=8), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("rating IN ('up', 'down')", name=op.f("ck_assistant_feedback_rating_valid")),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["assistant_messages.id"],
            name=op.f("fk_assistant_feedback_message_id_assistant_messages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_assistant_feedback_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_assistant_feedback")),
        sa.UniqueConstraint("message_id", "user_id", name=op.f("uq_assistant_feedback_message_id")),
    )

    # admin:assistant. Migration 0001 inserts every code in app.core.permissions, so on a fresh database
    # the row already exists; on an older database this adds it and grants it to admin.
    op.execute(
        "INSERT INTO permissions (code, description) "
        "VALUES ('admin:assistant', 'Review assistant turns, traces and feedback') "
        "ON CONFLICT (code) DO NOTHING"
    )
    op.execute(
        "INSERT INTO role_permissions (role_id, permission_id) "
        "SELECT r.id, p.id FROM roles r, permissions p "
        "WHERE r.code = 'admin' AND p.code = 'admin:assistant' ON CONFLICT DO NOTHING"
    )


def downgrade() -> None:
    op.execute("DELETE FROM permissions WHERE code = 'admin:assistant'")
    op.drop_table("assistant_feedback")
    op.drop_column("assistant_messages", "started_at")
    op.drop_column("assistant_messages", "step")
    op.drop_constraint(
        op.f("fk_assistant_turns_parent_turn_id_assistant_turns"), "assistant_turns", type_="foreignkey"
    )
    op.drop_column("assistant_turns", "cancel_requested_at")
    op.drop_column("assistant_turns", "duration_ms")
    op.drop_column("assistant_turns", "toolset_version")
    op.drop_column("assistant_turns", "parent_turn_id")
    op.execute("UPDATE assistant_turns SET status = 'FAILED' WHERE status IN ('CANCELLED', 'BUDGET_EXCEEDED')")
    op.drop_constraint(op.f("ck_assistant_turns_status_valid"), "assistant_turns", type_="check")
    op.create_check_constraint(op.f("ck_assistant_turns_status_valid"), "assistant_turns", OLD_STATUSES)
