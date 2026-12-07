"""Create the real-estate business schema."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_business_foundation"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist WITH SCHEMA public")
    op.create_table(
        "properties",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("slug", sa.String(80), nullable=False, unique=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("city", sa.String(100), nullable=False),
        sa.Column("neighborhood", sa.String(100), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("amenities", postgresql.JSONB(), nullable=False, server_default="[]"),
    )
    op.create_index("ix_properties_city_lookup", "properties", [sa.text("lower(city)")])
    op.create_table(
        "property_units",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("property_id", sa.Uuid(), sa.ForeignKey("properties.id", ondelete="CASCADE"), nullable=False),
        sa.Column("unit_number", sa.String(30), nullable=False),
        sa.Column("bedrooms", sa.SmallInteger(), nullable=False),
        sa.Column("area_sqft", sa.Integer(), nullable=False),
        sa.Column("monthly_rent", sa.Numeric(12, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.UniqueConstraint("property_id", "unit_number", name="uq_property_units_number"),
        sa.CheckConstraint("bedrooms >= 0 AND area_sqft > 0", name="ck_property_units_size"),
        sa.CheckConstraint("monthly_rent > 0", name="ck_property_units_rent"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_property_units_currency"),
    )
    op.create_table(
        "availability",
        sa.Column("unit_id", sa.Uuid(), sa.ForeignKey("property_units.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("available_from", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "status IN ('available', 'reserved', 'occupied', 'maintenance')",
            name="ck_availability_status",
        ),
        sa.CheckConstraint(
            "(status = 'available') = (available_from IS NOT NULL)",
            name="ck_availability_date",
        ),
    )
    op.create_table(
        "customers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("email", name="uq_customers_email"),
        sa.CheckConstraint("email = lower(email)", name="ck_customers_normalized_email"),
    )
    op.create_table(
        "appointments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("unit_id", sa.Uuid(), sa.ForeignKey("property_units.id"), nullable=False),
        sa.Column("customer_id", sa.Uuid(), sa.ForeignKey("customers.id"), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="confirmed"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("ends_at > starts_at", name="ck_appointments_time_order"),
        sa.CheckConstraint("status IN ('confirmed', 'cancelled')", name="ck_appointments_status"),
        postgresql.ExcludeConstraint(
            ("unit_id", "="),
            (sa.func.tstzrange(sa.column("starts_at"), sa.column("ends_at")), "&&"),
            where=sa.text("status = 'confirmed'"),
            name="ex_appointments_unit_overlap",
        ),
        postgresql.ExcludeConstraint(
            ("customer_id", "="),
            (sa.func.tstzrange(sa.column("starts_at"), sa.column("ends_at")), "&&"),
            where=sa.text("status = 'confirmed'"),
            name="ex_appointments_customer_overlap",
        ),
    )
    op.create_index("ix_appointments_unit_id", "appointments", ["unit_id"])
    op.create_index("ix_appointments_customer_id", "appointments", ["customer_id"])
    op.create_table(
        "conversations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("customer_id", sa.Uuid(), sa.ForeignKey("customers.id", ondelete="SET NULL")),
        sa.Column("channel", sa.String(16), nullable=False, server_default="text"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
        sa.Column("summary", sa.Text()),
        sa.CheckConstraint("channel IN ('text', 'browser_voice', 'phone')", name="ck_conversations_channel"),
        sa.CheckConstraint("ended_at >= started_at", name="ck_conversations_time_order"),
    )
    op.create_index("ix_conversations_customer_id", "conversations", ["customer_id"])
    op.create_table(
        "messages",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("conversation_id", sa.Uuid(), sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("role IN ('user', 'assistant', 'tool')", name="ck_messages_role"),
    )
    op.create_index("ix_messages_conversation_id", "messages", ["conversation_id"])
    op.create_table(
        "knowledge_documents",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(100), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("content_sha256 ~ '^[0-9a-f]{64}$'", name="ck_knowledge_documents_sha256"),
    )


def downgrade() -> None:
    op.drop_table("knowledge_documents")
    op.drop_table("messages")
    op.drop_table("conversations")
    op.drop_table("appointments")
    op.drop_table("customers")
    op.drop_table("availability")
    op.drop_table("property_units")
    op.drop_table("properties")
    # btree_gist is shared by the database and may be used by other schemas.
