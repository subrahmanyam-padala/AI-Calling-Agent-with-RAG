from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, EmailStr, Field, model_validator

from backend.app.appointments.schemas import AppointmentDetails
from backend.app.knowledge.schemas import Citation
from backend.app.properties.schemas import PropertyAvailability, PropertyDetails, PropertySummary


class Intent(StrEnum):
    KNOWLEDGE = "search_knowledge"
    SEARCH = "search_properties"
    AVAILABILITY = "check_availability"
    PRICING = "get_pricing"
    PROPERTY = "get_property"
    COMPARISON = "compare_properties"
    SCHEDULE = "schedule_viewing"
    APPOINTMENT = "get_appointment"
    CANCELLATION = "cancel_appointment"
    ESCALATE = "escalate"
    CONFIRM = "confirm"
    DECLINE = "decline"
    HELP = "help"
    GREETING = "greeting"
    OUT_OF_DOMAIN = "out_of_domain"


class BookingFields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    unit_id: UUID | None = None
    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None
    name: str | None = Field(default=None, min_length=1, max_length=120, pattern=r"^[^\x00-\x1F\x7F]+$")
    email: EmailStr | None = Field(default=None, max_length=254)


class TurnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    request_id: UUID
    message: str = Field(min_length=1, max_length=1000, pattern=r"^[^\x00]+$")
    property_id: UUID | None = None
    unit_id: UUID | None = None
    appointment_id: UUID | None = None
    booking: BookingFields | None = None
    confirmation_id: UUID | None = None

    @model_validator(mode="after")
    def validate_unit_reference(self) -> "TurnRequest":
        if self.unit_id and self.booking and self.booking.unit_id and self.unit_id != self.booking.unit_id:
            raise ValueError("The unit references must agree")
        return self


class ViewingProposal(BaseModel):
    id: UUID
    unit_id: UUID
    unit_number: str
    property_name: str
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    expires_at: AwareDatetime


class CancellationProposal(BaseModel):
    kind: Literal["cancellation"]
    id: UUID
    appointment_id: UUID
    starts_at: AwareDatetime
    expires_at: AwareDatetime


PendingConfirmation = ViewingProposal | CancellationProposal


class ConversationMemory(BaseModel):
    turns: int = 0
    property_id: UUID | None = None
    property_name: str | None = None
    unit_id: UUID | None = None
    appointment_id: UUID | None = None
    draft: BookingFields | None = None
    proposal: PendingConfirmation | None = None
    last_intent: Intent | None = None
    last_knowledge_question: str | None = Field(default=None, max_length=400)

    def clear_booking(self) -> None:
        self.draft = None
        self.proposal = None


class SupportDetails(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: Literal["queued", "resolved"]
    created_at: datetime


class ToolAction(BaseModel):
    name: Intent
    outcome: Literal["success", "no_evidence", "error", "timeout"]
    duration_ms: int = Field(ge=0)
    error_code: str | None = None


class TurnOutcome(BaseModel):
    reply: str
    citations: list[Citation] = Field(default_factory=list)
    properties: list[PropertySummary] | None = None
    property_details: PropertyDetails | None = None
    pricing: PropertyDetails | None = None
    availability: PropertyAvailability | None = None
    appointment: AppointmentDetails | None = None
    support: SupportDetails | None = None


class TurnResponse(TurnOutcome):
    conversation_id: UUID
    request_id: UUID
    number: int
    intent: Intent
    action: ToolAction | None = None
    pending_confirmation: PendingConfirmation | None = None
    routing_fallback: bool = False


class ConversationDetails(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    channel: str
    started_at: datetime
    ended_at: datetime | None
    summary: str | None
    pending_confirmation: PendingConfirmation | None = None
    support: SupportDetails | None = None


class TranscriptMessage(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    turn_id: UUID | None
    role: Literal["user", "assistant", "tool"]
    content: str
    created_at: datetime


class TurnActivity(BaseModel):
    request_id: UUID
    number: int
    intent: Intent
    action: ToolAction | None
    routing_fallback: bool
    created_at: datetime
