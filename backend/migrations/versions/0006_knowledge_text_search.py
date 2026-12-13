"""Index existing and newly ingested knowledge chunks for lexical retrieval."""

import sqlalchemy as sa
from alembic import op

revision = "0006_knowledge_text_search"
down_revision = "0005_dashboard"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_knowledge_chunks_text_search", "knowledge_chunks",
                    [sa.text("to_tsvector('english'::regconfig, content)")], postgresql_using="gin")


def downgrade() -> None:
    op.drop_index("ix_knowledge_chunks_text_search", table_name="knowledge_chunks")
