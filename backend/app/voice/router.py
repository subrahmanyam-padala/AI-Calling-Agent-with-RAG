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
    reason = request.app.state.voice_unavailable_reason
    return {"consent_version": CONSENT_VERSION, "stt_provider": settings.voice_stt_provider,
            "stt_model": request.app.state.voice.stt_model,
            "tts_provider": settings.voice_tts_provider, "tts_language": settings.voice_tts_language,
            "provider_profile": provider_profile(settings),
            "processors": processors, "enabled": settings.public_voice_enabled and reason is None,
            "unavailable_reason": reason if settings.public_voice_enabled else None}


@router.websocket("/ws")
async def audio_socket(socket: WebSocket) -> None:
    if not socket.app.state.settings.public_voice_enabled:
        await socket.close(1008)
        return
    origin = socket.headers.get("origin")
    allowed = {value.strip() for value in socket.app.state.settings.voice_allowed_origins.split(",")}
    if origin is not None and origin not in allowed:
        await socket.close(1008)
        return
    if reason := socket.app.state.voice_unavailable_reason:
        await socket.accept()
        await socket.send_json({"type": "error", "code": "recognizer_unavailable", "message": reason})
        await socket.close(1008)
        return
    address = socket.client.host if socket.client else "unknown"
    if socket.app.state.rates.consume(address, "voice_connect", 30):
        await socket.accept()
        await socket.send_json({"type": "error", "code": "rate_limited", "message": "Too many calls. Try again shortly."})
        await socket.close(1013)
        return
    await VoiceSocket(socket, socket.app.state.voice).run()
