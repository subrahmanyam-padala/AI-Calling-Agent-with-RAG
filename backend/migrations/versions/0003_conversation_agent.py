"""Persist agent turns, booking proposals, and support handoffs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003_conversation_agent"
down_revision = "0002_knowledge_chunks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("conversations", sa.Column("agent_state", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")))
    op.create_table(
        "agent_turns",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("conversation_id", sa.Uuid(), sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("route", sa.String(32), nullable=False),
        sa.Column("response", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("conversation_id", "request_id", name="uq_agent_turns_request"),
        sa.UniqueConstraint("conversation_id", "number", name="uq_agent_turns_order"),
        sa.CheckConstraint("number > 0", name="ck_agent_turns_number"),
        sa.CheckConstraint("request_hash ~ '^[0-9a-f]{64}$'", name="ck_agent_turns_hash"),
    )
    op.create_table(
        "support_escalations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("conversation_id", sa.Uuid(), sa.ForeignKey("conversations.id", ondelete="CASCADE"),
                  nullable=False, unique=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="queued"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('queued', 'resolved')", name="ck_support_escalations_status"),
    )
    op.add_column("messages", sa.Column("turn_id", sa.Uuid()))
    op.create_foreign_key("fk_messages_agent_turn", "messages", "agent_turns", ["turn_id"], ["id"], ondelete="CASCADE")
    op.create_index("ix_messages_turn_id", "messages", ["turn_id"])
    op.add_column("appointments", sa.Column("conversation_id", sa.Uuid()))
    op.create_foreign_key(
        "fk_appointments_conversation", "appointments", "conversations", ["conversation_id"], ["id"], ondelete="SET NULL"
    )
    op.create_index("ix_appointments_conversation_id", "appointments", ["conversation_id"])


def downgrade() -> None:
    op.drop_column("appointments", "conversation_id")
    op.drop_column("messages", "turn_id")
    op.drop_table("support_escalations")
    op.drop_table("agent_turns")
    op.drop_column("conversations", "agent_state")
