from fastapi import APIRouter, Request, WebSocket

from backend.app.core.config import Settings
from backend.app.voice.protocol import CONSENT_VERSION
from backend.app.voice.session import VoiceSocket

router = APIRouter(prefix="/voice", tags=["voice"])


def provider_profile(settings: Settings) -> str:
    return ",".join((settings.voice_stt_provider, settings.voice_tts_provider,
                     settings.agent_router, settings.rag_answer_provider))


@router.get("/config")
def config(request: Request) -> dict:
    settings = request.app.state.settings
    processors = []
    if settings.voice_stt_provider == "deepgram":
        processors.append("Deepgram receives audio for transcription.")
    if settings.voice_tts_provider == "elevenlabs":
        processors.append("ElevenLabs receives reply text to generate speech.")
    if "gemini" in (settings.agent_router, settings.rag_answer_provider):
        processors.append("Gemini may receive transcripts and relevant excerpts to process requests.")
    return {"consent_version": CONSENT_VERSION, "stt_provider": settings.voice_stt_provider,
            "tts_provider": settings.voice_tts_provider, "provider_profile": provider_profile(settings),
            "processors": processors}


@router.websocket("/ws")
async def audio_socket(socket: WebSocket) -> None:
    origin = socket.headers.get("origin")
    allowed = {value.strip() for value in socket.app.state.settings.voice_allowed_origins.split(",")}
    if origin is not None and origin not in allowed:
        await socket.close(1008)
        return
    await VoiceSocket(socket, socket.app.state.voice).run()
