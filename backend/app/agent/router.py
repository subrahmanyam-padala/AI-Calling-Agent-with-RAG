from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from backend.app.agent import service
from backend.app.agent.schemas import ConversationDetails, TranscriptMessage, TurnActivity, TurnRequest, TurnResponse
from backend.app.core.errors import ErrorResponse
from backend.app.db.session import DatabaseSession

router = APIRouter(prefix="/conversations", tags=["conversations"], responses={404: {"model": ErrorResponse}})


def get_agent(request: Request) -> service.ConversationAgent:
    return request.app.state.agent


@router.post("", status_code=201)
def start(db: DatabaseSession) -> ConversationDetails:
    return service.start_conversation(db)


@router.get("/{conversation_id}")
def details(conversation_id: UUID, db: DatabaseSession) -> ConversationDetails:
    return service.conversation_details(db, conversation_id)


@router.post("/{conversation_id}/turns", responses={409: {"model": ErrorResponse}})
def turn(
    conversation_id: UUID, payload: TurnRequest, db: DatabaseSession,
    agent: Annotated[service.ConversationAgent, Depends(get_agent)],
) -> TurnResponse:
    return agent.turn(db, conversation_id, payload)


@router.get("/{conversation_id}/messages")
def messages(
    conversation_id: UUID, db: DatabaseSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 50, offset: Annotated[int, Query(ge=0)] = 0,
) -> list[TranscriptMessage]:
    return service.transcript(db, conversation_id, limit, offset)


@router.get("/{conversation_id}/actions")
def actions(
    conversation_id: UUID, db: DatabaseSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 50, offset: Annotated[int, Query(ge=0)] = 0,
) -> list[TurnActivity]:
    return service.turn_activity(db, conversation_id, limit, offset)


@router.post("/{conversation_id}/end")
def end(conversation_id: UUID, db: DatabaseSession) -> ConversationDetails:
    return service.end_conversation(db, conversation_id)
