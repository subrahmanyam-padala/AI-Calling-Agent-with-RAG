import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import NotRequired, TypedDict
from uuid import UUID, uuid4

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from backend.app.agent.catalog import named_properties, remember, resolve_target, search_filters
from backend.app.agent.routing import (
    SemanticRouter, appointment_reference, booking_fields_from_text, classify, has_booking_fields,
    normalize_words, wants_pricing_and_availability,
)
from backend.app.agent.schemas import (
    BookingFields, CancellationProposal, ConversationMemory, Intent, ToolAction, TurnOutcome, TurnRequest, ViewingProposal,
)
from backend.app.agent.tools import AgentTools, AppointmentArguments, ComparisonArguments, PropertyArguments, ToolCall
from backend.app.appointments.schemas import AppointmentCreate, CustomerInput
from backend.app.appointments.service import get_appointment
from backend.app.core.errors import ApiError
from backend.app.core.llm import StructuredLlm
from backend.app.db.models import AppointmentStatus, Property, PropertyUnit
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


def build_workflow(tools: AgentTools, llm: StructuredLlm | None, semantic: SemanticRouter | None):
    def route(state: TurnState) -> dict:
        intent, routing_fallback = classify(state["request"], state["memory"], llm, semantic)
        return {"intent": intent, "routing_fallback": routing_fallback}

    def prepare(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
        db = runtime.context.db
        memory = state["memory"]
        if memory.proposal and memory.proposal.expires_at <= datetime.now(UTC):
            memory.clear_booking()
        try:
            with db.begin_nested():
                planned = _prepare_call(db, runtime.context.conversation_id, state["intent"], state["request"], memory)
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
        outcome, action = tools.execute(
            state["call"], runtime.context.db, runtime.context.conversation_id, memory, state["request"]
        )
        if action.name == Intent.SCHEDULE:
            if outcome.appointment is not None:
                memory.appointment_id = outcome.appointment.id
                memory.clear_booking()
            elif action.error_code in {"unit_booking_conflict", "customer_booking_conflict", "unit_unavailable"}:
                memory.proposal = None
                outcome.reply += " Send a new viewing time to prepare another proposal."
        elif action.name == Intent.CANCELLATION and (outcome.appointment or action.error_code == "appointment_not_found"):
            memory.clear_booking()
        elif action.name == Intent.APPOINTMENT and outcome.appointment:
            memory.appointment_id = outcome.appointment.id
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
    db: Session, conversation_id: UUID, intent: Intent, request: TurnRequest, memory: ConversationMemory
) -> ToolCall | TurnOutcome:
    match intent:
        case Intent.CONFIRM:
            return _confirm(request, memory)
        case Intent.DECLINE:
            cancellation = isinstance(memory.proposal, CancellationProposal)
            memory.clear_booking()
            return TurnOutcome(reply="The cancellation request has been cleared." if cancellation else
                               "The pending viewing request has been cleared.")
        case Intent.SCHEDULE:
            return _prepare_viewing(db, request, memory)
        case Intent.PRICING | Intent.AVAILABILITY | Intent.PROPERTY:
            target = resolve_target(db, request, memory)
            if target.property is None:
                return TurnOutcome(reply="Which property or unit would you like me to check?")
            remember(memory, target)
            return ToolCall(intent, PropertyArguments(
                property_id=target.property.id, unit_id=memory.unit_id,
                include_pricing=intent == Intent.AVAILABILITY and wants_pricing_and_availability(request.message),
            ))
        case Intent.COMPARISON:
            matches = named_properties(db, request.message)
            if len(matches) != 2:
                return TurnOutcome(reply="Which two properties would you like me to compare?")
            return ToolCall(intent, ComparisonArguments(property_ids=(matches[0].id, matches[1].id)))
        case Intent.SEARCH:
            return ToolCall(intent, search_filters(db, request))
        case Intent.KNOWLEDGE:
            if len(request.message) > 400 or len(request.message) < 3:
                return TurnOutcome(reply="Please ask your knowledge question in 3 to 400 characters.")
            query = " ".join(request.message.split())
            matches = named_properties(db, query)
            if re.match(r"^(?:what about|how about|and at|and for)\b", query, re.I):
                if not memory.last_knowledge_question or len(matches) != 1:
                    return TurnOutcome(reply="Which property and policy or amenity would you like me to check?")
                previous = named_properties(db, memory.last_knowledge_question)
                query = memory.last_knowledge_question
                if len(previous) == 1:
                    labels = [previous[0].name, previous[0].slug.replace("-", " ")]
                    query = re.sub(r"\b(?:" + "|".join(re.escape(label) for label in labels) + r")\b",
                                   lambda _: matches[0].name, query, count=1, flags=re.I)
                else:
                    query = f"{query} At {matches[0].name}"
            if len(matches) == 1:
                memory.property_id, memory.property_name, memory.unit_id = matches[0].id, matches[0].name, None
            elif memory.property_id and memory.property_name and re.search(r"\b(?:there|that property|that building)\b", query, re.I):
                query = re.sub(r"\b(?:there|that property|that building)\b", memory.property_name, query, flags=re.I)
            question = Question(question=query)
            memory.last_knowledge_question = question.question
            return ToolCall(intent, question)
        case Intent.APPOINTMENT:
            appointment_id = request.appointment_id or appointment_reference(request.message) or memory.appointment_id
            if appointment_id is None:
                return TurnOutcome(reply="Please provide the appointment reference from this conversation.")
            return ToolCall(intent, AppointmentArguments(appointment_id=appointment_id))
        case Intent.CANCELLATION:
            appointment_id = request.appointment_id or appointment_reference(request.message) or memory.appointment_id
            if appointment_id is None:
                return TurnOutcome(reply="Which viewing would you like to cancel? Provide its reference from this conversation.")
            booking = get_appointment(db, appointment_id, conversation_id=conversation_id)
            if booking.status == AppointmentStatus.CANCELLED:
                return TurnOutcome(reply="That viewing is already cancelled.", appointment=booking)
            memory.clear_booking()
            memory.proposal = CancellationProposal(
                kind="cancellation", id=uuid4(), appointment_id=booking.id, starts_at=booking.starts_at,
                expires_at=datetime.now(UTC) + timedelta(minutes=10),
            )
            return TurnOutcome(reply=f"Please confirm cancellation of viewing {booking.id} on {booking.starts_at.isoformat()}.")
        case Intent.ESCALATE:
            return ToolCall(intent)
        case Intent.GREETING:
            if normalize_words(request.message).startswith(("thanks", "thank you")):
                return TurnOutcome(reply="You're welcome! I'm happy to help with any other property questions.")
            return TurnOutcome(reply="Hello! How can I help you with a property or viewing today?")
        case Intent.OUT_OF_DOMAIN:
            return TurnOutcome(reply="I can help with real-estate questions about listings, rent, policies, and viewings. What would you like to check?")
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

    labels = {"unit_id": "unit number", "starts_at": "start time with a UTC offset or a time like tomorrow at 3 PM India time",
              "name": "name", "email": "email"}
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
    if memory.proposal is None:
        return TurnOutcome(reply="There is no pending viewing to confirm. Please prepare a viewing first.")
    if (request.confirmation_id != memory.proposal.id or request.property_id or request.appointment_id
            or has_booking_fields(request)):
        return TurnOutcome(reply="Please confirm the current proposal using its confirmation ID and the message 'confirm'.")
    if isinstance(memory.proposal, CancellationProposal):
        return ToolCall(Intent.CANCELLATION, AppointmentArguments(appointment_id=memory.proposal.appointment_id))
    if memory.draft is None:
        return TurnOutcome(reply="The viewing details are incomplete. Please prepare a new viewing.")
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
