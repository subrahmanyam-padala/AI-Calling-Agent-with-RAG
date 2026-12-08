import argparse
import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import get_settings
from backend.app.core.logging import logger
from backend.app.db.models import AdminSession, AgentTurn, Conversation
from backend.app.db.session import make_engine


def purge(db: Session, days: int, active: tuple[UUID, ...] = ()) -> int:
    now = datetime.now(UTC)
    cutoff = now - timedelta(days=days)
    last_turn = select(func.max(AgentTurn.created_at)).where(AgentTurn.conversation_id == Conversation.id).scalar_subquery()
    with db.begin():
        db.execute(delete(AdminSession).where(AdminSession.expires_at <= now))
        stale = (select(Conversation.id)
                 .where(func.coalesce(Conversation.ended_at, last_turn, Conversation.started_at) < cutoff,
                        Conversation.id.not_in(active))
                 .with_for_update(skip_locked=True))
        removed = db.execute(delete(Conversation).where(Conversation.id.in_(stale)).returning(Conversation.id))
        return len(removed.all())


def purge_with_factory(sessions: sessionmaker, days: int, active: tuple[UUID, ...] = ()) -> int:
    with sessions() as db:
        return purge(db, days, active)


async def retention_loop(sessions: sessionmaker, days: int, active: set[UUID]) -> None:
    while True:
        try:
            removed = await asyncio.to_thread(purge_with_factory, sessions, days, tuple(active))
            if removed:
                logger.info("conversation_retention", extra={"fields": {"removed": removed}})
        except Exception as exc:
            logger.warning("conversation_retention_failed", extra={"fields": {"error_type": type(exc).__name__}})
        await asyncio.sleep(3600)


def main() -> None:
    parser = argparse.ArgumentParser(description="Purge conversations outside the configured retention period.")
    parser.parse_args()
    settings = get_settings()
    engine = make_engine(settings.database_url.get_secret_value())
    try:
        print(f"Deleted {purge_with_factory(sessionmaker(engine), settings.conversation_retention_days)} conversations.")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
