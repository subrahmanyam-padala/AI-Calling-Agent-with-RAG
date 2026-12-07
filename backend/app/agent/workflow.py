from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import NotRequired, TypedDict
from uuid import UUID, uuid4

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from backend.app.agent.catalog import remember, resolve_target, search_filters
from backend.app.agent.routing import appointment_reference, booking_fields_from_text, classify, has_booking_fields
from backend.app.agent.schemas import (
    BookingFields, ConversationMemory, Intent, ToolAction, TurnOutcome, TurnRequest, ViewingProposal,
)
from backend.app.agent.tools import AgentTools, AppointmentArguments, PropertyArguments, ToolCall
from backend.app.appointments.schemas import AppointmentCreate, CustomerInput
from backend.app.core.errors import ApiError
from backend.app.core.llm import StructuredLlm
from backend.app.db.models import Property, PropertyUnit
from backend.app.knowledge.schemas import Question


@dataclass(frozen=True)
class TurnContext:
    db: Session
    conversation_id: UUID


class TurnState(TypedDict):
    request: TurnRequest
    memory: ConversationMemory
    intent: NotRequired[Intent]
    routing_fallback: NotRequired[bool]
    call: NotRequired[ToolCall]
    outcome: NotRequired[TurnOutcome]
    action: NotRequired[ToolAction]


def build_workflow(tools: AgentTools, llm: StructuredLlm | None):
    def route(state: TurnState) -> dict:
        intent, routing_fallback = classify(state["request"], state["memory"], llm)
        return {"intent": intent, "routing_fallback": routing_fallback}

    def prepare(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
        db = runtime.context.db
        memory = state["memory"]
        if memory.proposal and memory.proposal.expires_at <= datetime.now(UTC):
            memory.clear_booking()
        try:
            with db.begin_nested():
                planned = _prepare_call(db, state["intent"], state["request"], memory)
        except ApiError as exc:
            planned = TurnOutcome(reply=str(exc))
        except (ValidationError, ValueError):
            planned = TurnOutcome(reply="Please check the request details and try again.")
        except DBAPIError:
            planned = TurnOutcome(reply="The business system could not validate that request. Please try again.")
        if isinstance(planned, ToolCall):
            return {"call": planned, "memory": memory}
        return {"outcome": planned, "memory": memory}

    def execute(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
        memory = state["memory"]
        outcome, action = tools.execute(state["call"], runtime.context.db, runtime.context.conversation_id, memory)
        if action.name == Intent.SCHEDULE:
            if outcome.appointment is not None:
                memory.appointment_id = outcome.appointment.id
                memory.clear_booking()
            elif action.error_code in {"unit_booking_conflict", "customer_booking_conflict", "unit_unavailable"}:
                memory.proposal = None
                outcome.reply += " Send a new viewing time to prepare another proposal."
        return {"outcome": outcome, "action": action, "memory": memory}

    graph = StateGraph(TurnState, context_schema=TurnContext)
    graph.add_node("route", route)
    graph.add_node("prepare", prepare)
    graph.add_node("execute", execute)
    graph.add_edge(START, "route")
    graph.add_edge("route", "prepare")
    graph.add_conditional_edges("prepare", lambda state: "tool" if "call" in state else "done", {
        "tool": "execute", "done": END,
    })
    graph.add_edge("execute", END)
    return graph.compile()


def _prepare_call(
    db: Session, intent: Intent, request: TurnRequest, memory: ConversationMemory
) -> ToolCall | TurnOutcome:
    match intent:
        case Intent.CONFIRM:
            return _confirm(request, memory)
        case Intent.DECLINE:
            memory.clear_booking()
            return TurnOutcome(reply="The pending viewing request has been cleared.")
        case Intent.SCHEDULE:
            return _prepare_viewing(db, request, memory)
        case Intent.PRICING | Intent.AVAILABILITY:
            target = resolve_target(db, request, memory)
            if target.property is None:
                return TurnOutcome(reply="Which property or unit would you like me to check?")
            remember(memory, target)
            return ToolCall(intent, PropertyArguments(property_id=target.property.id, unit_id=memory.unit_id))
        case Intent.SEARCH:
            return ToolCall(intent, search_filters(db, request))
        case Intent.KNOWLEDGE:
            if len(request.message) > 400 or len(request.message) < 3:
                return TurnOutcome(reply="Please ask your knowledge question in 3 to 400 characters.")
            return ToolCall(intent, Question(question=" ".join(request.message.split())))
        case Intent.APPOINTMENT:
            appointment_id = request.appointment_id or appointment_reference(request.message) or memory.appointment_id
            if appointment_id is None:
                return TurnOutcome(reply="Please provide the appointment reference from this conversation.")
            return ToolCall(intent, AppointmentArguments(appointment_id=appointment_id))
        case Intent.ESCALATE:
            return ToolCall(intent)
        case _:
            return TurnOutcome(reply="I can help with properties, live rent and availability, business policies, viewing appointments, or human support.")


def _prepare_viewing(db: Session, request: TurnRequest, memory: ConversationMemory) -> TurnOutcome:
    target = resolve_target(db, request, memory)
    incoming = booking_fields_from_text(request.message).model_dump(exclude_none=True)
    if request.booking:
        incoming.update(request.booking.model_dump(exclude_none=True))
    if target.unit:
        incoming["unit_id"] = target.unit.id

    draft = (memory.draft or BookingFields()).model_dump(exclude_none=True)
    if incoming.get("starts_at") != draft.get("starts_at") and "starts_at" in incoming:
        draft.pop("ends_at", None)
    if target.property and not target.unit and "unit_id" in draft:
        prior_unit = db.get(PropertyUnit, draft["unit_id"])
        if prior_unit is None or prior_unit.property_id != target.property.id:
            draft.pop("unit_id")
    draft.update(incoming)
    memory.draft = BookingFields.model_validate(draft)
    memory.proposal = None
    remember(memory, target)

    labels = {"unit_id": "unit number", "starts_at": "start time with a UTC offset", "name": "name", "email": "email"}
    missing = [label for field, label in labels.items() if field not in draft]
    if missing:
        return TurnOutcome(reply=f"To prepare the viewing, please provide the following. {', '.join(missing)}.")

    booking = _booking_details(memory.draft)
    unit = db.get(PropertyUnit, booking.unit_id)
    if unit is None:
        memory.clear_booking()
        return TurnOutcome(reply="I could not verify that unit. Please choose another unit.")
    property_ = db.get(Property, unit.property_id)
    memory.property_id, memory.property_name, memory.unit_id = property_.id, property_.name, unit.id
    memory.proposal = ViewingProposal(
        id=uuid4(), unit_id=unit.id, unit_number=unit.unit_number, property_name=property_.name,
        starts_at=booking.starts_at, ends_at=booking.ends_at, expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )
    return TurnOutcome(reply=(
        f"Please confirm a viewing for unit {unit.unit_number} at {property_.name} from "
        f"{booking.starts_at.isoformat()} to {booking.ends_at.isoformat()}."
    ))


def _confirm(request: TurnRequest, memory: ConversationMemory) -> ToolCall | TurnOutcome:
    if memory.proposal is None or memory.draft is None:
        return TurnOutcome(reply="There is no pending viewing to confirm. Please prepare a viewing first.")
    if (request.confirmation_id != memory.proposal.id or request.property_id or request.appointment_id
            or has_booking_fields(request)):
        return TurnOutcome(reply="Please confirm the current proposal using its confirmation ID and the message 'confirm'.")
    # The stored proposal is the source of truth, including the reviewed times and unit.
    try:
        booking = _booking_details(memory.draft, memory.proposal)
    except ValidationError:
        memory.clear_booking()
        return TurnOutcome(reply="That viewing time has passed. Please prepare a new viewing.")
    return ToolCall(Intent.SCHEDULE, booking)


def _booking_details(draft: BookingFields, proposal: ViewingProposal | None = None) -> AppointmentCreate:
    start = proposal.starts_at if proposal else draft.starts_at
    end = proposal.ends_at if proposal else (draft.ends_at or start + timedelta(minutes=30))
    return AppointmentCreate(
        unit_id=proposal.unit_id if proposal else draft.unit_id,
        starts_at=start, ends_at=end, customer=CustomerInput(name=draft.name, email=draft.email),
    )
