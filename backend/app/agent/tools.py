from concurrent.futures import ThreadPoolExecutor, TimeoutError
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import BoundedSemaphore
from time import perf_counter
from uuid import UUID

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from backend.app.agent.routing import direct_support_request, has_booking_fields
from backend.app.agent.schemas import (
    CancellationProposal, ConversationMemory, Intent, SupportDetails, ToolAction, TurnOutcome, TurnRequest, ViewingProposal,
)
from backend.app.appointments.schemas import AppointmentCreate
from backend.app.appointments.service import cancel_appointment, get_appointment, schedule_appointment
from backend.app.core.errors import ApiError
from backend.app.core.logging import logger
from backend.app.db.models import SupportEscalation
from backend.app.knowledge.schemas import Answer, Question
from backend.app.knowledge.service import KnowledgeService
from backend.app.properties.schemas import PropertyDetails, PropertyFilters, PropertySummary
from backend.app.properties.service import get_availability, get_property, search_properties


class PropertyArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    property_id: UUID
    unit_id: UUID | None = None
    include_pricing: bool = False


class AppointmentArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    appointment_id: UUID


class ComparisonArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    property_ids: tuple[UUID, UUID]

    @model_validator(mode="after")
    def distinct_properties(self) -> "ComparisonArguments":
        if self.property_ids[0] == self.property_ids[1]:
            raise ValueError("Choose two different properties")
        return self


@dataclass(frozen=True)
class ToolCall:
    name: Intent
    arguments: BaseModel | None = None


class AgentTools:
    def __init__(self, knowledge: KnowledgeService, engine: Engine, timeout: float) -> None:
        self.knowledge = knowledge
        self.engine = engine
        self.timeout = timeout
        self._slots = BoundedSemaphore(2)
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="agent-knowledge")

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    def execute(
        self, call: ToolCall, db: Session, conversation_id: UUID, memory: ConversationMemory, request: TurnRequest
    ) -> tuple[TurnOutcome, ToolAction]:
        started = perf_counter()
        status = "success"
        error_code = None
        try:
            _authorize(call, request, memory)
            with db.begin_nested():
                outcome = self._run(call, db, conversation_id, memory)
            if call.name == Intent.KNOWLEDGE and not outcome.citations:
                status = "no_evidence"
        except TimeoutError:
            status, error_code = "timeout", "tool_timeout"
            outcome = TurnOutcome(reply="The knowledge search took too long. Please try again.")
        except ApiError as exc:
            status, error_code = "error", exc.code
            outcome = TurnOutcome(reply=str(exc) if exc.status_code < 500 else "That service is temporarily unavailable. Please try again.")
        except ValidationError:
            status, error_code = "error", "invalid_tool_data"
            outcome = TurnOutcome(reply="I could not verify the information for that request. Please try again.")
        except DBAPIError as exc:
            timed_out = getattr(exc.orig, "sqlstate", None) in {"57014", "55P03"}
            status, error_code = ("timeout", "tool_timeout") if timed_out else ("error", "tool_unavailable")
            outcome = TurnOutcome(reply="The business system could not complete that request. Please try again.")
        except Exception as exc:
            status, error_code = "error", "tool_failed"
            logger.error("agent_tool_failed", extra={"fields": {"tool": call.name, "error_type": type(exc).__name__}})
            outcome = TurnOutcome(reply="I could not complete that request. Please try again.")
        action = ToolAction(
            name=call.name, outcome=status, duration_ms=round((perf_counter() - started) * 1000), error_code=error_code
        )
        return outcome, action

    def _run(self, call: ToolCall, db: Session, conversation_id: UUID, memory: ConversationMemory) -> TurnOutcome:
        match call.name:
            case Intent.KNOWLEDGE:
                request = Question.model_validate(call.arguments)
                answer = self._knowledge_answer(request.question)
                return TurnOutcome(reply=answer.answer, citations=answer.citations)
            case Intent.SEARCH:
                filters = PropertyFilters.model_validate(call.arguments)
                properties = [PropertySummary.model_validate(item) for item in search_properties(db, filters)]
                if len(properties) == 1:
                    memory.property_id, memory.property_name = properties[0].id, properties[0].name
                else:
                    memory.property_id, memory.property_name = None, None
                memory.unit_id = None
                if not properties:
                    return TurnOutcome(reply="I found no matching properties.", properties=[])
                listings = "\n".join(f"{prop.name} in {prop.neighborhood}, {prop.city}." for prop in properties)
                return TurnOutcome(reply=f"I found these properties.\n{listings}", properties=properties)
            case Intent.AVAILABILITY | Intent.PRICING:
                args = PropertyArguments.model_validate(call.arguments)
                return _property_outcome(db, call.name, args)
            case Intent.PROPERTY:
                args = PropertyArguments.model_validate(call.arguments)
                details = PropertyDetails.model_validate(get_property(db, args.property_id))
                amenities = f" Amenities include {', '.join(details.amenities)}." if details.amenities else ""
                return TurnOutcome(
                    reply=f"{details.name} is in {details.neighborhood}, {details.city}. {details.description}{amenities}",
                    property_details=details,
                )
            case Intent.COMPARISON:
                args = ComparisonArguments.model_validate(call.arguments)
                return _compare_properties(db, args.property_ids)
            case Intent.SCHEDULE:
                request = AppointmentCreate.model_validate(call.arguments)
                booked = schedule_appointment(db, request, conversation_id=conversation_id)
                return TurnOutcome(
                    reply=f"Your viewing is confirmed for {booked.starts_at.isoformat()}. Reference {booked.id}.",
                    appointment=booked,
                )
            case Intent.APPOINTMENT:
                args = AppointmentArguments.model_validate(call.arguments)
                booking = get_appointment(db, args.appointment_id, conversation_id=conversation_id)
                return TurnOutcome(
                    reply=f"Viewing {booking.id} is {booking.status.value} for {booking.starts_at.isoformat()}.",
                    appointment=booking,
                )
            case Intent.CANCELLATION:
                args = AppointmentArguments.model_validate(call.arguments)
                booking = cancel_appointment(db, args.appointment_id, conversation_id=conversation_id)
                return TurnOutcome(reply=f"Your viewing {booking.id} is cancelled.", appointment=booking)
            case Intent.ESCALATE:
                ticket = db.scalar(select(SupportEscalation).where(SupportEscalation.conversation_id == conversation_id))
                if ticket is None:
                    ticket = SupportEscalation(conversation_id=conversation_id)
                    db.add(ticket)
                    db.flush()
                support = SupportDetails.model_validate(ticket)
                return TurnOutcome(reply=f"Human support request {support.id} is {support.status}.", support=support)
            case _:
                raise ValueError("Unknown agent tool")

    def _knowledge_answer(self, question: str) -> Answer:
        if not self._slots.acquire(blocking=False):
            raise ApiError(503, "knowledge_busy", "The knowledge search is busy.")
        try:
            future = self._pool.submit(self._read_knowledge, question)
        except RuntimeError:
            self._slots.release()
            raise
        future.add_done_callback(lambda _: self._slots.release())
        try:
            return future.result(timeout=self.timeout)
        except TimeoutError:
            future.cancel()
            raise

    def _read_knowledge(self, question: str) -> Answer:
        with Session(self.engine) as db:
            return Answer.model_validate(self.knowledge.answer(db, question))


def _authorize(call: ToolCall, request: TurnRequest, memory: ConversationMemory) -> None:
    # Authorize against the original turn and server-side proposal, independent
    # of the graph's chosen tool and any model output.
    if call.name == Intent.ESCALATE:
        if call.arguments is not None or not direct_support_request(request.message):
            raise ApiError(403, "tool_denied", "Please request human support directly.")
    elif call.name in {Intent.SCHEDULE, Intent.CANCELLATION}:
        proposal = memory.proposal
        if (proposal is None or proposal.expires_at <= datetime.now(UTC) or request.confirmation_id != proposal.id
                or request.message.casefold().rstrip(".!") != "confirm"
                or request.property_id or request.appointment_id or has_booking_fields(request)):
            raise ApiError(403, "tool_denied", "Please confirm the current proposal.")
        if call.name == Intent.CANCELLATION:
            args = AppointmentArguments.model_validate(call.arguments)
            if isinstance(proposal, CancellationProposal) and args.appointment_id == proposal.appointment_id:
                return
        elif isinstance(proposal, ViewingProposal) and memory.draft:
            args = AppointmentCreate.model_validate(call.arguments)
            if (args.unit_id == proposal.unit_id and args.starts_at == proposal.starts_at
                    and args.ends_at == proposal.ends_at and args.customer.email == memory.draft.email
                    and args.customer.name == memory.draft.name):
                return
        raise ApiError(403, "tool_denied", "The requested action does not match the current proposal.")


def _property_outcome(db: Session, intent: Intent, args: PropertyArguments) -> TurnOutcome:
    property_ = get_property(db, args.property_id)
    outcome = TurnOutcome(reply="")
    if intent == Intent.PRICING or args.include_pricing:
        details = PropertyDetails.model_validate(property_)
        units = [unit for unit in details.units if args.unit_id is None or unit.id == args.unit_id]
        prices = "\n".join(f"Unit {unit.unit_number} rents for {unit.currency} {unit.monthly_rent:,.2f} per month." for unit in units)
        reply = f"Current rents at {details.name}.\n{prices}" if prices else f"No unit prices are listed for {details.name}."
        outcome.reply = reply
        outcome.pricing = details.model_copy(update={"units": units})
        if intent == Intent.PRICING:
            return outcome

    availability = get_availability(db, args.property_id)
    units = [unit for unit in availability.units if args.unit_id is None or unit.id == args.unit_id]
    statuses = []
    for unit in units:
        if unit.available_now:
            status = "available now"
        elif unit.available_from:
            status = f"available from {unit.available_from.isoformat()}"
        else:
            status = unit.status.value if unit.status else "availability unknown"
        statuses.append(f"Unit {unit.unit_number} is {status}." if unit.status else f"Availability is unknown for unit {unit.unit_number}.")
    reply = (f"Live availability at {property_.name}.\n" + "\n".join(statuses)) if statuses else f"No units are listed for {property_.name}."
    outcome.reply = f"{outcome.reply}\n{reply}" if outcome.reply else reply
    outcome.availability = availability.model_copy(update={"units": units})
    return outcome


def _compare_properties(db: Session, property_ids: tuple[UUID, UUID]) -> TurnOutcome:
    properties = [PropertyDetails.model_validate(get_property(db, property_id)) for property_id in property_ids]
    lines = []
    for item in properties:
        live = get_availability(db, item.id)
        currencies = sorted({unit.currency for unit in live.units})
        prices = ", ".join(
            f"{currency} {min(unit.monthly_rent for unit in live.units if unit.currency == currency):,.2f}"
            for currency in currencies
        )
        counts = sum(unit.available_now for unit in live.units)
        pricing = f"Listed monthly rent starts at {prices}." if prices else "No rents are listed."
        lines.append(f"{item.name} in {item.neighborhood}, {item.city}. {pricing} {counts} units available now.")
    return TurnOutcome(reply="\n".join(lines), properties=[PropertySummary.model_validate(item) for item in properties])
