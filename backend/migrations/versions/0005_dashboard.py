"""Add administrator sessions and persisted voice telemetry."""

import sqlalchemy as sa
from alembic import op

revision = "0005_dashboard"
down_revision = "0004_browser_voice"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "admin_sessions",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("credential_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_admin_sessions_expires_at", "admin_sessions", ["expires_at"])
    op.create_table(
        "voice_timings",
        sa.Column("conversation_id", sa.Uuid(), sa.ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("request_id", sa.Uuid(), primary_key=True),
        sa.Column("transcription_ms", sa.Float()),
        sa.Column("agent_ms", sa.Float(), nullable=False),
        sa.Column("synthesis_ms", sa.Float()),
        sa.Column("total_ms", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_voice_timings_created_at", "voice_timings", ["created_at"])


def downgrade() -> None:
    op.drop_table("voice_timings")
    op.drop_table("admin_sessions")
