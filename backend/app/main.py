import asyncio
from collections.abc import AsyncIterator
from contextlib import ExitStack, asynccontextmanager, suppress
from typing import Literal

from fastapi import APIRouter, Depends, FastAPI
from fastapi.exceptions import RequestValidationError
from httpx2 import AsyncClient
from psycopg.errors import UndefinedTable
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError, OperationalError, ProgrammingError
from sqlalchemy.orm import sessionmaker
from starlette.exceptions import HTTPException

from backend.app.admin.retention import retention_loop
from backend.app.admin.router import router as admin_router
from backend.app.agent.router import router as agent_router
from backend.app.agent.routing import SemanticRouter
from backend.app.agent.service import ConversationAgent
from backend.app.agent.tools import AgentTools
from backend.app.appointments.router import router as appointment_router
from backend.app.core.access import RateLimits, limit_api, require_admin
from backend.app.core.config import Settings, get_settings
from backend.app.core.errors import (
    ApiError,
    ErrorResponse,
    handle_api_error,
    handle_database_error,
    handle_http_error,
    handle_validation_error,
)
from backend.app.core.logging import configure_logging, log_request, logger
from backend.app.core.llm import GeminiLlm
from backend.app.db.models import AdminSession, AgentTurn, KnowledgeChunk, Property, VoiceSession, VoiceTiming
from backend.app.db.session import DatabaseSession, make_engine
from backend.app.knowledge.router import router as knowledge_router
from backend.app.knowledge.embeddings import BgeEmbeddings
from backend.app.knowledge.service import make_knowledge_service
from backend.app.properties.router import router as property_router
from backend.app.voice.providers import FasterWhisperTranscriber, VoskTranscriber, speech_providers
from backend.app.voice.router import provider_profile, router as voice_router
from backend.app.voice.session import VoiceRuntime


class HealthStatus(BaseModel):
    status: Literal["ok", "ready"]


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.database_url.get_secret_value())
        app.state.settings = settings
        app.state.rates = RateLimits()
        app.state.sessions = sessionmaker(engine, expire_on_commit=False)
        embeddings = BgeEmbeddings(settings.rag_model_cache)
        resources = ExitStack()
        llm = None
        if "gemini" in (settings.agent_router, settings.rag_answer_provider) and settings.gemini_api_key:
            key = settings.gemini_api_key.get_secret_value()
            client = resources.enter_context(GeminiLlm.open_client(key))
            llm = GeminiLlm(key, settings.gemini_model, client)
        app.state.knowledge = make_knowledge_service(settings, embeddings, llm)
        tools = AgentTools(app.state.knowledge, engine, settings.agent_knowledge_timeout_seconds)

        def prepare_knowledge() -> None:
            with app.state.sessions() as db:
                if not app.state.knowledge.has_content(db):
                    return
            embeddings.prepare()

        try:
            # An empty index needs no model. Ingestion loads it before committing chunks.
            # Keep liveness available for diagnosing a missing database or model.
            app.state.embedding_ready = True
            try:
                await asyncio.to_thread(prepare_knowledge)
            except (DBAPIError, ApiError) as exc:
                app.state.embedding_ready = False
                logger.warning("knowledge_init_failed", extra={"fields": {"error_type": type(exc).__name__}})
            router = llm if settings.agent_router == "gemini" else None
            app.state.agent = ConversationAgent(tools, router, SemanticRouter(embeddings))
            async with AsyncClient(timeout=8) as client:
                stt, tts = speech_providers(settings, client)
                stt_model = {
                    "vosk": settings.voice_vosk_model.name,
                    "faster_whisper": settings.voice_whisper_model.name,
                    "deepgram": settings.deepgram_model,
                }.get(settings.voice_stt_provider)
                app.state.voice_unavailable_reason = (
                    "Speech recognition is disabled. Configure a speech recognizer to start calls." if stt is None else None
                )
                if settings.public_voice_enabled and isinstance(stt, (VoskTranscriber, FasterWhisperTranscriber)):
                    try:
                        await asyncio.to_thread(stt.prepare)
                    except Exception as exc:
                        logger.error("voice_recognizer_init_failed", extra={"fields": {
                            "provider": settings.voice_stt_provider, "model": stt_model, "error_type": type(exc).__name__,
                        }})
                        app.state.voice_unavailable_reason = "The offline speech recognizer could not load its model. Check the server configuration."
                app.state.voice = VoiceRuntime(app.state.sessions, app.state.agent, stt, tts,
                                               provider_profile(settings), set(), app.state.rates, stt_model,
                                               settings.voice_min_confidence, settings.voice_log_transcript_text)
                if settings.public_voice_enabled and app.state.voice_unavailable_reason is None:
                    logger.info("voice_recognizer_ready", extra={"fields": {
                        "provider": settings.voice_stt_provider, "model": stt_model,
                    }})
                retention = asyncio.create_task(retention_loop(
                    app.state.sessions, settings.conversation_retention_days, app.state.voice.active,
                ))
                try:
                    yield
                finally:
                    retention.cancel()
                    with suppress(asyncio.CancelledError):
                        await retention
        finally:
            tools.close()
            resources.close()
            engine.dispose()

    app = FastAPI(title="AI Calling Agent Business API", version="1.0.0", lifespan=lifespan)
    app.middleware("http")(limit_api)
    app.middleware("http")(log_request)
    app.add_exception_handler(ApiError, handle_api_error)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(OperationalError, handle_database_error)
    app.add_exception_handler(HTTPException, handle_http_error)

    @app.get("/health/live", tags=["health"])
    def liveness() -> HealthStatus:
        return HealthStatus(status="ok")

    @app.get("/health/ready", tags=["health"], responses={503: {"model": ErrorResponse}})
    def readiness(db: DatabaseSession) -> HealthStatus:
        try:
            db.execute(select(Property.id).limit(1))
            db.execute(select(KnowledgeChunk.id).limit(1))
            db.execute(select(AgentTurn.id).limit(1))
            db.execute(select(VoiceSession.conversation_id).limit(1))
            db.execute(select(VoiceTiming.conversation_id).limit(1))
            db.execute(select(AdminSession.token_hash).limit(1))
        except ProgrammingError as exc:
            if isinstance(exc.orig, UndefinedTable):
                raise ApiError(503, "database_not_migrated", "Apply the database migrations.") from exc
            raise
        if not app.state.embedding_ready:
            raise ApiError(503, "knowledge_not_ready", "Check the knowledge model and restart the service.")
        return HealthStatus(status="ready")

    api = APIRouter(prefix="/api/v1", responses={
        422: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    })
    api.include_router(property_router)
    admin_only = [Depends(require_admin)]
    api.include_router(appointment_router, dependencies=admin_only)
    api.include_router(knowledge_router, dependencies=admin_only)
    api.include_router(agent_router, dependencies=admin_only)
    api.include_router(voice_router)
    api.include_router(admin_router)
    app.include_router(api)
    return app
