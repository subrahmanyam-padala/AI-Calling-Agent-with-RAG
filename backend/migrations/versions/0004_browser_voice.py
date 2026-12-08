"""Record browser voice consent and reconnect credentials."""

import sqlalchemy as sa
from alembic import op

revision = "0004_browser_voice"
down_revision = "0003_conversation_agent"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "voice_sessions",
        sa.Column("conversation_id", sa.Uuid(), sa.ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("resume_hash", sa.String(64), nullable=False),
        sa.Column("consent_version", sa.String(32), nullable=False),
        sa.Column("provider_profile", sa.String(80), nullable=False),
        sa.Column("consented_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("resume_hash ~ '^[0-9a-f]{64}$'", name="ck_voice_sessions_resume_hash"),
    )


def downgrade() -> None:
    op.drop_table("voice_sessions")
