from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import ExcludeConstraint, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class AvailabilityStatus(StrEnum):
    AVAILABLE = "available"
    RESERVED = "reserved"
    OCCUPIED = "occupied"
    MAINTENANCE = "maintenance"


class AppointmentStatus(StrEnum):
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"


class Base(DeclarativeBase):
    type_annotation_map = {datetime: sa.DateTime(timezone=True)}


class Property(Base):
    __tablename__ = "properties"
    __table_args__ = (sa.Index("ix_properties_city_lookup", sa.func.lower(sa.column("city"))),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    slug: Mapped[str] = mapped_column(sa.String(80), unique=True)
    name: Mapped[str] = mapped_column(sa.String(160))
    city: Mapped[str] = mapped_column(sa.String(100))
    neighborhood: Mapped[str] = mapped_column(sa.String(100))
    description: Mapped[str] = mapped_column(sa.Text)
    amenities: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")

    units: Mapped[list[PropertyUnit]] = relationship(order_by="PropertyUnit.unit_number")


class PropertyUnit(Base):
    __tablename__ = "property_units"
    __table_args__ = (
        sa.UniqueConstraint("property_id", "unit_number", name="uq_property_units_number"),
        sa.CheckConstraint("bedrooms >= 0 AND area_sqft > 0", name="ck_property_units_size"),
        sa.CheckConstraint("monthly_rent > 0", name="ck_property_units_rent"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_property_units_currency"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    property_id: Mapped[UUID] = mapped_column(sa.ForeignKey("properties.id", ondelete="CASCADE"))
    unit_number: Mapped[str] = mapped_column(sa.String(30))
    bedrooms: Mapped[int] = mapped_column(sa.SmallInteger)
    area_sqft: Mapped[int]
    monthly_rent: Mapped[Decimal] = mapped_column(sa.Numeric(12, 2))
    currency: Mapped[str] = mapped_column(sa.String(3))

    availability: Mapped[Availability | None] = relationship()


class Availability(Base):
    __tablename__ = "availability"
    __table_args__ = (
        sa.CheckConstraint(
            "status IN ('available', 'reserved', 'occupied', 'maintenance')",
            name="ck_availability_status",
        ),
        sa.CheckConstraint(
            "(status = 'available') = (available_from IS NOT NULL)",
            name="ck_availability_date",
        ),
    )

    unit_id: Mapped[UUID] = mapped_column(
        sa.ForeignKey("property_units.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str] = mapped_column(sa.String(16))
    available_from: Mapped[datetime | None]
    updated_at: Mapped[datetime] = mapped_column(server_default=sa.func.now(), onupdate=sa.func.now())


class Customer(Base):
    __tablename__ = "customers"
    __table_args__ = (
        sa.UniqueConstraint("email", name="uq_customers_email"),
        sa.CheckConstraint("email = lower(email)", name="ck_customers_normalized_email"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(sa.String(120))
    email: Mapped[str] = mapped_column(sa.String(254))
    created_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())


class Appointment(Base):
    __tablename__ = "appointments"
    __table_args__ = (
        sa.CheckConstraint("ends_at > starts_at", name="ck_appointments_time_order"),
        sa.CheckConstraint("status IN ('confirmed', 'cancelled')", name="ck_appointments_status"),
        ExcludeConstraint(
            ("unit_id", "="),
            (sa.func.tstzrange(sa.column("starts_at"), sa.column("ends_at")), "&&"),
            where=sa.text("status = 'confirmed'"),
            name="ex_appointments_unit_overlap",
        ),
        ExcludeConstraint(
            ("customer_id", "="),
            (sa.func.tstzrange(sa.column("starts_at"), sa.column("ends_at")), "&&"),
            where=sa.text("status = 'confirmed'"),
            name="ex_appointments_customer_overlap",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    unit_id: Mapped[UUID] = mapped_column(sa.ForeignKey("property_units.id"), index=True)
    customer_id: Mapped[UUID] = mapped_column(sa.ForeignKey("customers.id"), index=True)
    conversation_id: Mapped[UUID | None] = mapped_column(
        sa.ForeignKey("conversations.id", name="fk_appointments_conversation", ondelete="SET NULL"), index=True
    )
    starts_at: Mapped[datetime]
    ends_at: Mapped[datetime]
    status: Mapped[str] = mapped_column(sa.String(16), server_default=AppointmentStatus.CONFIRMED)
    created_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        sa.CheckConstraint("channel IN ('text', 'browser_voice', 'phone')", name="ck_conversations_channel"),
        sa.CheckConstraint("ended_at >= started_at", name="ck_conversations_time_order"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    customer_id: Mapped[UUID | None] = mapped_column(
        sa.ForeignKey("customers.id", ondelete="SET NULL"), index=True
    )
    channel: Mapped[str] = mapped_column(sa.String(16), server_default="text")
    started_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())
    ended_at: Mapped[datetime | None]
    summary: Mapped[str | None] = mapped_column(sa.Text)
    agent_state: Mapped[dict] = mapped_column(JSONB, server_default=sa.text("'{}'::jsonb"))


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        sa.CheckConstraint("role IN ('user', 'assistant', 'tool')", name="ck_messages_role"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(
        sa.ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    turn_id: Mapped[UUID | None] = mapped_column(
        sa.ForeignKey("agent_turns.id", name="fk_messages_agent_turn", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(sa.String(16))
    content: Mapped[str] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())


class KnowledgeDocument(Base):
    __tablename__ = "knowledge_documents"
    __table_args__ = (
        sa.CheckConstraint("content_sha256 ~ '^[0-9a-f]{64}$'", name="ck_knowledge_documents_sha256"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    filename: Mapped[str] = mapped_column(sa.String(255))
    content_type: Mapped[str] = mapped_column(sa.String(100))
    content_sha256: Mapped[str] = mapped_column(sa.String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())


class KnowledgeChunk(Base):
    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        sa.UniqueConstraint("document_id", "ordinal", name="uq_knowledge_chunks_document_ordinal"),
        sa.CheckConstraint("ordinal >= 0 AND (page IS NULL OR page > 0)", name="ck_knowledge_chunks_position"),
        sa.CheckConstraint("length(content) > 0", name="ck_knowledge_chunks_content"),
        sa.Index("ix_knowledge_chunks_text_search", sa.text("to_tsvector('english'::regconfig, content)"), postgresql_using="gin"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    document_id: Mapped[UUID] = mapped_column(sa.ForeignKey("knowledge_documents.id", ondelete="CASCADE"))
    ordinal: Mapped[int]
    page: Mapped[int | None]
    content: Mapped[str] = mapped_column(sa.Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(384))


class AgentTurn(Base):
    __tablename__ = "agent_turns"
    __table_args__ = (
        sa.UniqueConstraint("conversation_id", "request_id", name="uq_agent_turns_request"),
        sa.UniqueConstraint("conversation_id", "number", name="uq_agent_turns_order"),
        sa.CheckConstraint("number > 0", name="ck_agent_turns_number"),
        sa.CheckConstraint("request_hash ~ '^[0-9a-f]{64}$'", name="ck_agent_turns_hash"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(sa.ForeignKey("conversations.id", ondelete="CASCADE"))
    request_id: Mapped[UUID]
    request_hash: Mapped[str] = mapped_column(sa.String(64))
    number: Mapped[int]
    route: Mapped[str] = mapped_column(sa.String(32))
    response: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())


class SupportEscalation(Base):
    __tablename__ = "support_escalations"
    __table_args__ = (sa.CheckConstraint("status IN ('queued', 'resolved')", name="ck_support_escalations_status"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(
        sa.ForeignKey("conversations.id", ondelete="CASCADE"), unique=True
    )
    status: Mapped[str] = mapped_column(sa.String(16), server_default="queued")
    created_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())


class VoiceSession(Base):
    __tablename__ = "voice_sessions"
    __table_args__ = (
        sa.CheckConstraint("resume_hash ~ '^[0-9a-f]{64}$'", name="ck_voice_sessions_resume_hash"),
    )

    conversation_id: Mapped[UUID] = mapped_column(
        sa.ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True
    )
    resume_hash: Mapped[str] = mapped_column(sa.String(64))
    consent_version: Mapped[str] = mapped_column(sa.String(32))
    provider_profile: Mapped[str] = mapped_column(sa.String(80))
    consented_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())


class AdminSession(Base):
    __tablename__ = "admin_sessions"

    token_hash: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    credential_hash: Mapped[str] = mapped_column(sa.String(64))
    expires_at: Mapped[datetime] = mapped_column(index=True)


class VoiceTiming(Base):
    __tablename__ = "voice_timings"

    conversation_id: Mapped[UUID] = mapped_column(sa.ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True)
    request_id: Mapped[UUID] = mapped_column(primary_key=True)
    transcription_ms: Mapped[float | None]
    agent_ms: Mapped[float]
    synthesis_ms: Mapped[float | None]
    total_ms: Mapped[float]
    created_at: Mapped[datetime] = mapped_column(server_default=sa.func.now(), index=True)
