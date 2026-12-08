from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
from secrets import token_urlsafe
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.agent.service import conversation_details, transcript
from backend.app.core.errors import ApiError
from backend.app.db.models import Conversation, Message, VoiceSession
from backend.app.voice.protocol import CONSENT_VERSION, Start


@dataclass(frozen=True)
class ConnectedCall:
    id: UUID
    token: str


@dataclass(frozen=True)
class CallSnapshot:
    history: list[dict]
    proposal: dict | None


def connect_call(db: Session, request: Start, provider_profile: str) -> ConnectedCall:
    with db.begin():
        if request.conversation_id is not None and request.resume_token is not None:
            token = request.resume_token
            voice = db.get(VoiceSession, request.conversation_id)
            conversation = db.get(Conversation, request.conversation_id)
            if voice is None or conversation is None or not compare_digest(voice.resume_hash, _hash(token)):
                raise ApiError(403, "resume_denied", "The voice session could not be resumed.")
            if conversation.ended_at is not None:
                raise ApiError(409, "call_ended", "This voice session has ended. Start a new call.")
            if voice.provider_profile != provider_profile or voice.consent_version != CONSENT_VERSION:
                raise ApiError(409, "consent_changed", "The speech configuration changed. Start a new call to consent again.")
        else:
            token = token_urlsafe(32)
            conversation = Conversation(channel="browser_voice")
            db.add(conversation)
            db.flush()
            db.add(VoiceSession(conversation_id=conversation.id, resume_hash=_hash(token),
                                consent_version=CONSENT_VERSION, provider_profile=provider_profile))

        return ConnectedCall(conversation.id, token)


def call_snapshot(db: Session, conversation_id: UUID) -> CallSnapshot:
    details = conversation_details(db, conversation_id)
    if details.ended_at is not None:
        raise ApiError(409, "call_ended", "This voice session has ended. Start a new call.")
    count = db.scalar(select(func.count()).select_from(Message).where(Message.conversation_id == conversation_id))
    history = transcript(db, conversation_id, 60, max(0, count - 60))
    return CallSnapshot(
        [message.model_dump(mode="json") for message in history],
        details.pending_confirmation.model_dump(mode="json") if details.pending_confirmation else None,
    )


def _hash(token: str) -> str:
    return sha256(token.encode("ascii")).hexdigest()
