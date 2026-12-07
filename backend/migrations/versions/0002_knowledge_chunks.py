"""Enable pgvector and store indexed knowledge chunks."""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision = "0002_knowledge_chunks"
down_revision = "0001_business_foundation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
    op.create_table(
        "knowledge_chunks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("document_id", sa.Uuid(), sa.ForeignKey("knowledge_documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("page", sa.Integer()),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(384), nullable=False),
        sa.UniqueConstraint("document_id", "ordinal", name="uq_knowledge_chunks_document_ordinal"),
        sa.CheckConstraint("ordinal >= 0 AND (page IS NULL OR page > 0)", name="ck_knowledge_chunks_position"),
        sa.CheckConstraint("length(content) > 0", name="ck_knowledge_chunks_content"),
    )


def downgrade() -> None:
    op.drop_table("knowledge_chunks")
    # The extension may be used by other schemas in this database.
