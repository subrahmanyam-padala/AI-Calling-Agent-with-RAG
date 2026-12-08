from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.db.models import AgentTurn, Appointment, Conversation, SupportEscalation, VoiceTiming


def dashboard_analytics(db: Session, days: int) -> dict:
    since = datetime.now(UTC) - timedelta(days=days)
    outcome = AgentTurn.response["action"]["outcome"].astext
    tool = AgentTurn.response["action"]["name"].astext
    actions = db.execute(select(tool, outcome, func.count()).where(
        AgentTurn.created_at >= since, tool.is_not(None),
    ).group_by(tool, outcome).order_by(tool, outcome)).all()
    latency = {}
    fields = {"transcription": VoiceTiming.transcription_ms, "agent": VoiceTiming.agent_ms,
              "synthesis": VoiceTiming.synthesis_ms, "total": VoiceTiming.total_ms}
    for label, column in fields.items():
        count, median, p95 = db.execute(select(
            func.count(column), func.percentile_cont(0.5).within_group(column),
            func.percentile_cont(0.95).within_group(column),
        ).where(VoiceTiming.created_at >= since)).one()
        latency[label] = {"count": count, "p50_ms": _rounded(median), "p95_ms": _rounded(p95)}
    knowledge = {status: count for name, status, count in actions if name == "search_knowledge"}
    return {
        "days": days,
        "conversations": db.scalar(select(func.count()).select_from(Conversation).where(Conversation.started_at >= since)),
        "closed_conversations": db.scalar(select(func.count()).select_from(Conversation).where(Conversation.ended_at >= since)),
        "appointed_viewings": db.scalar(select(func.count()).select_from(Appointment).where(Appointment.created_at >= since)),
        "queued_support": db.scalar(select(func.count()).select_from(SupportEscalation).where(
            SupportEscalation.created_at >= since, SupportEscalation.status == "queued")),
        "knowledge_answers": knowledge.get("success", 0), "knowledge_abstentions": knowledge.get("no_evidence", 0),
        "knowledge_errors": knowledge.get("error", 0) + knowledge.get("timeout", 0),
        "voice_latency": latency,
        "tool_outcomes": [{"tool": name, "outcome": status, "count": count} for name, status, count in actions],
    }


def _rounded(value: float | None) -> float | None:
    return round(value, 2) if value is not None else None
