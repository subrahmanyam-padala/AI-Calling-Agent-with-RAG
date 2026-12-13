import json
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID, uuid4

from langgraph.errors import GraphRecursionError
from sqlalchemy import case, func, select, text
from sqlalchemy.orm import Session

from backend.app.agent.routing import SemanticRouter
from backend.app.agent.schemas import (
    ConversationDetails, ConversationMemory, Intent, PendingConfirmation, SupportDetails, ToolAction,
    TranscriptMessage, TurnActivity, TurnOutcome, TurnRequest, TurnResponse,
)
from backend.app.agent.tools import AgentTools
from backend.app.agent.workflow import TurnContext, build_workflow
from backend.app.core.errors import ApiError
from backend.app.core.llm import StructuredLlm
from backend.app.db.models import AgentTurn, Appointment, Conversation, Message, SupportEscalation

_TOOL_LABELS = {
    Intent.KNOWLEDGE: ("knowledge answer", "knowledge answers"), Intent.SEARCH: ("property search", "property searches"),
    Intent.AVAILABILITY: ("availability check", "availability checks"), Intent.PRICING: ("pricing check", "pricing checks"),
    Intent.SCHEDULE: ("viewing confirmation", "viewing confirmations"), Intent.APPOINTMENT: ("appointment lookup", "appointment lookups"),
    Intent.CANCELLATION: ("viewing cancellation", "viewing cancellations"), Intent.PROPERTY: ("property lookup", "property lookups"),
    Intent.COMPARISON: ("property comparison", "property comparisons"),
}


class ConversationAgent:
    def __init__(self, tools: AgentTools, llm: StructuredLlm | None = None, semantic: SemanticRouter | None = None) -> None:
        self._graph = build_workflow(tools, llm, semantic)

    def turn(
        self, db: Session, conversation_id: UUID, request: TurnRequest, *, channel: str = "text"
    ) -> TurnResponse:
        payload = request.model_dump(mode="json", exclude={"request_id"})
        digest = sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

        with db.begin():
            _set_deadlines(db)
            conversation = _conversation(db, conversation_id, lock=True)
            if conversation.channel != channel:
                raise ApiError(404, "conversation_not_found", "Conversation not found for this channel.")
            existing = db.scalar(select(AgentTurn).where(
                AgentTurn.conversation_id == conversation_id, AgentTurn.request_id == request.request_id,
            ))
            if existing is not None:
                if existing.request_hash != digest:
                    raise ApiError(409, "request_id_reused", "Use a new request ID when the turn details change.")
                return TurnResponse.model_validate(existing.response)
            if conversation.ended_at is not None:
                raise ApiError(409, "conversation_ended", "Start a new conversation to continue.")

            memory = ConversationMemory.model_validate(conversation.agent_state)
            try:
                result = self._graph.invoke(
                    {"request": request, "memory": memory},
                    context=TurnContext(db, conversation_id),
                    config={"recursion_limit": 6},
                )
            except GraphRecursionError as exc:
                # Roll back the turn and any writes if a graph change exceeds the limit.
                raise ApiError(503, "agent_step_limit", "The agent could not finish that turn. Please try again.") from exc
            memory = result["memory"]
            memory.turns += 1
            outcome: TurnOutcome = result["outcome"]
            if result["intent"] in {Intent.PRICING, Intent.AVAILABILITY, Intent.PROPERTY, Intent.KNOWLEDGE, Intent.APPOINTMENT}:
                memory.last_intent = result["intent"]
            response = TurnResponse(
                **outcome.model_dump(), conversation_id=conversation_id, request_id=request.request_id,
                number=memory.turns, intent=result["intent"], action=result.get("action"),
                pending_confirmation=_active_proposal(memory), routing_fallback=result["routing_fallback"],
            )
            if response.action and response.action.name == Intent.SCHEDULE and response.appointment:
                appointment = db.get(Appointment, response.appointment.id)
                conversation.customer_id = appointment.customer_id
            _record_turn(db, conversation, request, response, digest, memory)
            return response


def start_conversation(db: Session) -> ConversationDetails:
    with db.begin():
        conversation = Conversation(channel="text")
        db.add(conversation)
        db.flush()
        return ConversationDetails.model_validate(conversation)


def conversation_details(db: Session, conversation_id: UUID) -> ConversationDetails:
    return _details(db, _conversation(db, conversation_id))


def end_conversation(db: Session, conversation_id: UUID, *, channel: str = "text") -> ConversationDetails:
    with db.begin():
        _set_deadlines(db)
        conversation = _conversation(db, conversation_id, lock=True)
        if conversation.channel != channel:
            raise ApiError(404, "conversation_not_found", "Conversation not found for this channel.")
        if conversation.ended_at is None:
            memory = ConversationMemory.model_validate(conversation.agent_state)
            memory.clear_booking()
            conversation.agent_state = memory.model_dump(mode="json")
            conversation.ended_at = datetime.now(UTC)
            conversation.summary = _summary(db, conversation.id, memory)
        return _details(db, conversation)


def transcript(db: Session, conversation_id: UUID, limit: int, offset: int) -> list[TranscriptMessage]:
    _conversation(db, conversation_id)
    stmt = (
        select(Message)
        .outerjoin(AgentTurn, AgentTurn.id == Message.turn_id)
        .where(Message.conversation_id == conversation_id)
        .order_by(AgentTurn.number.asc().nulls_first(), Message.created_at,
                  case((Message.role == "user", 0), (Message.role == "assistant", 1), else_=2), Message.id)
        .limit(limit).offset(offset)
    )
    return [TranscriptMessage.model_validate(row) for row in db.scalars(stmt)]


def turn_activity(db: Session, conversation_id: UUID, limit: int, offset: int) -> list[TurnActivity]:
    _conversation(db, conversation_id)
    action = AgentTurn.response["action"]
    fallback = AgentTurn.response["routing_fallback"]
    stmt = (
        select(AgentTurn.request_id, AgentTurn.number, AgentTurn.route, AgentTurn.created_at, action, fallback)
        .where(AgentTurn.conversation_id == conversation_id)
        .order_by(AgentTurn.number)
        .limit(limit).offset(offset)
    )
    return [TurnActivity(
        request_id=request_id, number=number, intent=route, created_at=created_at,
        action=ToolAction.model_validate(value) if value else None, routing_fallback=bool(fallback_used),
    ) for request_id, number, route, created_at, value, fallback_used in db.execute(stmt)]


def _set_deadlines(db: Session) -> None:
    db.execute(text("SET LOCAL lock_timeout = '4s'"))
    db.execute(text("SET LOCAL statement_timeout = '5s'"))


def _conversation(db: Session, conversation_id: UUID, *, lock: bool = False) -> Conversation:
    stmt = select(Conversation).where(Conversation.id == conversation_id)
    conversation = db.scalar(stmt.with_for_update() if lock else stmt)
    if conversation is None:
        raise ApiError(404, "conversation_not_found", "Conversation not found.")
    return conversation


def _details(db: Session, conversation: Conversation) -> ConversationDetails:
    ticket = db.scalar(select(SupportEscalation).where(SupportEscalation.conversation_id == conversation.id))
    memory = ConversationMemory.model_validate(conversation.agent_state)
    return ConversationDetails.model_validate(conversation).model_copy(update={
        "pending_confirmation": _active_proposal(memory),
        "support": SupportDetails.model_validate(ticket) if ticket else None,
    })


def _active_proposal(memory: ConversationMemory) -> PendingConfirmation | None:
    if memory.proposal and memory.proposal.expires_at > datetime.now(UTC):
        return memory.proposal
    return None


def _record_turn(
    db: Session, conversation: Conversation, request: TurnRequest, response: TurnResponse,
    digest: str, memory: ConversationMemory,
) -> None:
    turn_id = uuid4()
    db.add(AgentTurn(
        id=turn_id, conversation_id=conversation.id, request_id=request.request_id, request_hash=digest,
        number=response.number, route=response.intent.value, response=response.model_dump(mode="json"),
    ))
    db.flush()
    db.add_all([
        Message(conversation_id=conversation.id, turn_id=turn_id, role="user", content=request.message),
        Message(conversation_id=conversation.id, turn_id=turn_id, role="assistant", content=response.reply),
    ])
    conversation.agent_state = memory.model_dump(mode="json")
    conversation.summary = _summary(db, conversation.id, memory)


def _summary(db: Session, conversation_id: UUID, memory: ConversationMemory) -> str:
    if not memory.turns:
        return "No conversation turns recorded."
    name = AgentTurn.response["action"]["name"].astext
    outcome = AgentTurn.response["action"]["outcome"].astext
    counts = db.execute(select(name, func.count()).where(
        AgentTurn.conversation_id == conversation_id, outcome == "success", name != Intent.ESCALATE,
    ).group_by(name).order_by(name)).all()
    turn_label = "turn" if memory.turns == 1 else "turns"
    sentences = [f"The conversation has {memory.turns} recorded {turn_label}."]
    if counts:
        items = []
        for tool, count in counts:
            singular, plural = _TOOL_LABELS[tool]
            items.append(f"{count} {singular if count == 1 else plural}")
        completed = items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]
        sentences.append(f"Completed {completed}.")
    if memory.property_name:
        sentences.append(f"Last property discussed was {memory.property_name}.")
    if _active_proposal(memory):
        sentences.append("A viewing proposal awaits confirmation.")
    support_status = db.scalar(select(SupportEscalation.status).where(SupportEscalation.conversation_id == conversation_id))
    if support_status:
        sentences.append(f"The human support request is {support_status}.")
    return " ".join(sentences)
