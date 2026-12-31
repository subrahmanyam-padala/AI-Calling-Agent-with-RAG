import asyncio
import base64
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from struct import pack
from threading import Barrier
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from httpx2 import AsyncClient, MockTransport, Response
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect

from backend.app.db.models import VoiceSession
from backend.app.main import create_app
from backend.app.voice.audio import END_SILENCE_FRAMES, FRAME_BYTES, FRAME_SAMPLES, TurnDetector
from backend.app.voice.protocol import CONSENT_VERSION
from backend.app.voice.providers import (
    DeepgramTranscriber, ElevenLabsSynthesizer, FasterWhisperTranscriber, MockSynthesizer, RecognizerBusy,
    SpeechError, VoskTranscriber,
)
from backend.app.voice.recognition import Recognition, diagnostic_text, rejection_reason

PATH = "/api/v1/voice/ws"
ORIGIN = {"origin": "http://127.0.0.1:5173"}
VOICED = pack("<h", 2400) * FRAME_SAMPLES
QUIET = bytes(FRAME_BYTES)


def start(socket, **details):
    socket.send_json({"type": "start", "consent": True, "consent_version": CONSENT_VERSION,
                      "provider_profile": "mock,browser,local,local", **details})
    return socket.receive_json()


def say(socket, voice_frames=12):
    for frame in [VOICED] * voice_frames + [QUIET] * END_SILENCE_FRAMES:
        socket.send_bytes(frame)


def next_event(socket, event_type):
    for _ in range(15):
        event = socket.receive_json()
        if event["type"] == event_type:
            return event
        assert event["type"] != "error", event
    raise AssertionError(f"No {event_type} event")


def finish_reply(socket):
    reply = next_event(socket, "speech")
    socket.send_json({"type": "playback_done", "request_id": reply["request_id"]})
    assert next_event(socket, "state")["status"] == "listening"


def test_turn_detector_has_onset_short_noise_filter_and_end_silence():
    vad = TurnDetector()
    assert not vad.feed(QUIET).started
    assert not vad.feed(VOICED).started
    assert not vad.feed(VOICED).started
    assert vad.feed(VOICED).started
    for _ in range(END_SILENCE_FRAMES - 1):
        assert not vad.feed(QUIET).finished
    rejected = vad.feed(QUIET)
    assert rejected.finished and rejected.utterance is None
    for _ in range(12):
        vad.feed(VOICED)
    for _ in range(END_SILENCE_FRAMES):
        accepted = vad.feed(QUIET)
    assert accepted.finished and accepted.utterance == VOICED * 12 + QUIET * 5


def test_turn_detector_tolerates_a_pause_and_discards_truncated_audio():
    vad = TurnDetector()
    background = pack("<h", 220) * FRAME_SAMPLES
    for _ in range(50):
        assert not vad.feed(background).started
    for _ in range(8):
        vad.feed(VOICED)
    for _ in range(50):
        assert not vad.feed(background).finished
    for _ in range(8):
        vad.feed(VOICED)
    vad.discard_until_silence()
    for _ in range(12):
        assert not vad.feed(VOICED).started
    for _ in range(END_SILENCE_FRAMES):
        result = vad.feed(background)
    assert result.finished and result.utterance is None
    for _ in range(3):
        result = vad.feed(VOICED)
    assert result.started


def test_origin_and_consent_are_required(client, engine):
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(PATH, headers={"origin": "http://elsewhere.test"}):
        pass
    with client.websocket_connect(PATH, headers=ORIGIN) as socket:
        assert start(socket, consent=False)["code"] == "consent_required"
    with client.websocket_connect(PATH, headers=ORIGIN) as socket:
        assert start(socket, provider_profile="previous-profile")["code"] == "consent_changed"
    with client.websocket_connect(PATH, headers=ORIGIN) as socket:
        socket.send_bytes(VOICED)
        assert socket.receive_json()["code"] == "consent_required"
    with client.websocket_connect(PATH, headers=ORIGIN) as socket:
        capture = {"encoding": "pcm_s16le", "sample_rate": 48000, "channels": 1, "frame_ms": 20}
        assert start(socket, capture=capture)["code"] == "invalid_audio_format"
    with engine.connect() as db:
        assert not db.scalars(select(VoiceSession)).all()


def test_offline_model_initialization_failure_disables_calls(client, monkeypatch):
    def missing_model(self):
        raise FileNotFoundError("Test model unavailable")

    monkeypatch.setattr(VoskTranscriber, "prepare", missing_model)
    settings = client.app.state.settings.model_copy(update={"voice_stt_provider": "vosk"})
    with TestClient(create_app(settings)) as broken:
        playback = broken.get("/api/v1/voice/config").json()
        assert playback["stt_provider"] == "vosk" and not playback["enabled"]
        assert "could not load its model" in playback["unavailable_reason"]
        with broken.websocket_connect(PATH, headers=ORIGIN) as socket:
            assert socket.receive_json()["code"] == "recognizer_unavailable"
        assert broken.get("/health/live").status_code == 200


def test_preview_does_not_route_and_distinct_final_utterances_do(client):
    class FixtureRecognition:
        def __init__(self):
            self.messages = iter(("Good morning", "Is unit A-302 available?"))

        async def preview(self, pcm):
            return "draft words"

        async def transcribe(self, pcm):
            return Recognition(next(self.messages))

    client.app.state.voice = replace(client.app.state.voice, transcriber=FixtureRecognition())
    with client.websocket_connect(PATH, headers=ORIGIN) as socket:
        conversation = start(socket)["conversation_id"]
        for _ in range(51):
            socket.send_bytes(VOICED)
        partial = next_event(socket, "transcript_partial")
        assert partial["text"] == "draft words"
        assert client.get(f"/api/v1/conversations/{conversation}/messages").json() == []
        for _ in range(END_SILENCE_FRAMES):
            socket.send_bytes(QUIET)
        final = next_event(socket, "transcript")
        assert final["text"] == "Good morning" and final["request_id"] == partial["request_id"]
        assert next_event(socket, "turn")["turn"]["intent"] == "greeting"
        finish_reply(socket)
        say(socket)
        second = next_event(socket, "transcript")
        assert second["text"] == "Is unit A-302 available?" and second["request_id"] != final["request_id"]
        assert next_event(socket, "turn")["turn"]["action"]["name"] == "check_availability"
    messages = client.get(f"/api/v1/conversations/{conversation}/messages").json()
    assert [message["content"] for message in messages if message["role"] == "user"] == [final["text"], second["text"]]


def test_pcm_to_live_tool_to_audio_and_persisted_transcript(client, engine):
    client.app.state.voice = replace(client.app.state.voice, synthesizer=MockSynthesizer())
    with client.websocket_connect(PATH, headers=ORIGIN) as socket:
        session = start(socket)
        assert session["type"] == "session"
        socket.send_bytes(b"invalid frame")
        assert socket.receive_json()["code"] == "invalid_audio"
        say(socket)
        user = next_event(socket, "transcript")
        assert user["text"] == "What is the rent at Cedar Court?"
        result = next_event(socket, "turn")["turn"]
        assert result["request_id"] == user["request_id"]
        assert result["action"]["name"] == "get_pricing"
        assert result["pricing"]["units"][0]["monthly_rent"] == "36500.00"
        speech = next_event(socket, "speech")
        assert base64.b64decode(speech["audio"]).startswith(b"RIFF")
        latency = next_event(socket, "latency")
        assert 0 <= latency["transcription_ms"] <= latency["total_ms"]
        assert 0 <= latency["agent_ms"] <= latency["total_ms"]
        assert latency["synthesis_ms"] >= 0
        socket.send_json({"type": "playback_done", "request_id": speech["request_id"]})
        socket.send_json({"type": "end"})
        assert "pricing check" in next_event(socket, "ended")["summary"]

    conversation_id = session["conversation_id"]
    with engine.connect() as db:
        consent = db.execute(select(VoiceSession.consent_version, VoiceSession.resume_hash).where(
            VoiceSession.conversation_id == UUID(conversation_id)
        )).one()
        assert consent.consent_version == CONSENT_VERSION
        assert len(consent.resume_hash) == 64 and consent.resume_hash != session["resume_token"]
    messages = client.get(f"/api/v1/conversations/{conversation_id}/messages").json()
    assert [message["role"] for message in messages] == ["user", "assistant"]


def test_pause_and_reply_playback_both_drop_input_audio(client):
    with client.websocket_connect(PATH, headers=ORIGIN) as socket:
        start(socket)
        socket.send_json({"type": "pause"})
        assert socket.receive_json()["status"] == "paused"
        say(socket)
        socket.send_json({"type": "resume"})
        assert socket.receive_json()["status"] == "listening"
        say(socket)
        speech = next_event(socket, "speech")
        next_event(socket, "latency")
        say(socket, voice_frames=60)
        socket.send_json({"type": "playback_done", "request_id": speech["request_id"]})
        assert next_event(socket, "state")["status"] == "listening"
        say(socket)
        assert next_event(socket, "turn")["turn"]["number"] == 2


def test_low_confidence_and_isolated_words_do_not_reach_the_agent(client):
    class UnreliableRecognition:
        results = iter((Recognition("top", 0.98), Recognition("uncertain words", 0.33),
                        Recognition("What is the rent at Cedar Court?", 0.97)))

        async def transcribe(self, pcm):
            return next(self.results)

    client.app.state.voice = replace(client.app.state.voice, transcriber=UnreliableRecognition())
    with client.websocket_connect(PATH, headers=ORIGIN) as socket:
        conversation = start(socket)["conversation_id"]
        for _ in range(2):
            say(socket, voice_frames=52)
            assert next_event(socket, "error")["code"] == "transcript_uncertain"
        assert client.get(f"/api/v1/conversations/{conversation}/messages").json() == []
        say(socket)
        assert next_event(socket, "turn")["turn"]["action"]["name"] == "get_pricing"


def test_diagnostic_text_omits_contacts_and_credentials():
    assert diagnostic_text("What is the rent at Cedar Court?") == "What is the rent at Cedar Court?"
    for text in ("someone@example.com", "my number is 0000", "this is the password", "example dot com"):
        assert diagnostic_text(text) == "[redacted]"


@pytest.mark.parametrize("review", [False, True])
def test_two_final_decodes_are_isolated_and_slots_are_released(review):
    barrier = Barrier(2, timeout=5)

    class Model:
        def transcribe(self, samples, **options):
            barrier.wait()
            text = "Hello" if samples[0] == 0 else "Good morning"
            scores = [0.47, 0.96, 0.98] if review else []
            return [SimpleNamespace(text=text, words=[SimpleNamespace(probability=p) for p in scores])], None

    provider = FasterWhisperTranscriber(Path("unused"), 2, Path("review") if review else None)
    provider._model = Model()
    if provider._review:
        provider._review._model = Model()

    async def run():
        for _ in range(2):
            results = await asyncio.gather(provider.transcribe(QUIET), provider.transcribe(VOICED))
            assert [r.text for r in results] == ["Hello", "Good morning"]

    asyncio.run(run())


def test_incomplete_speech_and_busy_recognizer_never_create_turns(client):
    class SpeechSequence:
        results = iter([Recognition("I would like to.", 0.97), Recognition("A question", 0.78, 0.39)])

        async def transcribe(self, pcm):
            result = next(self.results, None)
            if result is None:
                raise RecognizerBusy()
            return result

    client.app.state.voice = replace(client.app.state.voice, transcriber=SpeechSequence())
    with client.websocket_connect(PATH) as socket:
        conversation = start(socket)["conversation_id"]
        for code in ["transcript_uncertain", "transcript_uncertain", "voice_busy"]:
            say(socket)
            assert next_event(socket, "error")["code"] == code
        assert client.get(f"/api/v1/conversations/{conversation}/messages").json() == []


def test_review_only_runs_for_uncertain_words_and_never_for_previews():
    class Model:
        def __init__(self, probabilities):
            self.calls = 0
            self.probabilities = probabilities

        def transcribe(self, samples, **options):
            self.calls += 1
            words = [SimpleNamespace(probability=value) for value in self.probabilities] if options["word_timestamps"] else []
            return [SimpleNamespace(text="A spoken property question", words=words)], None

    provider = FasterWhisperTranscriber(Path("primary"), 2, Path("review"))
    provider._model = Model([0.45, 0.91, 0.92, 0.96])
    provider._review._model = Model([0.9, 0.91, 0.92, 0.96])

    async def run():
        await provider.preview(VOICED * 110)
        assert provider._review._model.calls == 0
        result = await provider.transcribe(VOICED)
        assert result.weakest_word == 0.9 and provider._review._model.calls == 1
        provider._model.probabilities[0] = 0.9
        await provider.transcribe(VOICED)
        assert provider._review._model.calls == 1

    asyncio.run(run())


def test_review_agreement_requires_matching_words_and_respects_minimum_confidence():
    primary = Recognition("Can I visit tomorrow?", 0.79, 0.25)
    agreed = primary.with_review(Recognition("Can I visit tomorrow.", 0.78, 0.24))
    assert agreed.corroborated
    assert rejection_reason(agreed, 4, 1200, 0.68) is None
    assert rejection_reason(agreed, 4, 1200, 0.85) == "low_confidence"
    disputed = primary.with_review(Recognition("Can I visit today?", 0.78, 0.24))
    assert rejection_reason(disputed, 4, 1200, 0.68) == "low_confidence"
    assert not primary.with_review(Recognition(primary.text, 0.55, 0.24)).corroborated


def test_high_confidence_question_skips_redundant_review_and_short_preview():
    class Model:
        calls = 0

        def transcribe(self, samples, **options):
            self.calls += 1
            scores = [0.94, 0.98, 0.99, 0.96, 0.54, 0.95]
            words = [SimpleNamespace(probability=p) for p in scores]
            return [SimpleNamespace(text="What is the price at home?", words=words)], None

    provider = FasterWhisperTranscriber(Path("primary"), 2, Path("review"))
    provider._model = Model()
    provider._review._model = Model()

    async def run():
        assert await provider.preview(VOICED * 100) == ""
        assert provider._model.calls == 0
        await provider.preview(VOICED * 150)
        assert provider._model.calls == 1
        result = await provider.transcribe(VOICED)
        assert provider._model.calls == 2 and provider._review._model.calls == 0
        assert rejection_reason(result, 6, 2000, 0.68) is None

    asyncio.run(run())


def test_resume_restores_history_and_rejects_wrong_credentials(client):
    with client.websocket_connect(PATH) as socket:
        session = start(socket)
        say(socket)
        next_event(socket, "turn")
    with client.websocket_connect(PATH) as socket:
        denied = start(socket, conversation_id=session["conversation_id"], resume_token="x" * 43)
        assert denied["code"] == "resume_denied"
    credentials = {key: session[key] for key in ("conversation_id", "resume_token")}
    with client.websocket_connect(PATH) as socket:
        resumed = start(socket, **credentials, paused=True)
        assert resumed["type"] == "session" and resumed["paused"]
        assert len(resumed["history"]) == 2
        socket.send_json({"type": "end"})
        next_event(socket, "ended")
    with client.websocket_connect(PATH) as socket:
        assert start(socket, **credentials)["code"] == "call_ended"


def test_active_calls_reject_cross_session_tokens_and_duplicate_connections(client):
    with client.websocket_connect(PATH) as first, client.websocket_connect(PATH) as second:
        a, b = start(first), start(second)
        assert a["conversation_id"] != b["conversation_id"]
        with client.websocket_connect(PATH) as other:
            assert start(other, conversation_id=a["conversation_id"], resume_token=b["resume_token"])["code"] == "resume_denied"
        with client.websocket_connect(PATH) as duplicate:
            assert start(duplicate, conversation_id=a["conversation_id"], resume_token=a["resume_token"])["code"] == "call_busy"
        say(first)
        assert next_event(first, "turn")["turn"]["conversation_id"] == a["conversation_id"]
        assert client.get(f"/api/v1/conversations/{b['conversation_id']}/messages").json() == []


def test_recovers_from_transcription_and_synthesis_failures(client):
    class FailFirst:
        attempts = 0

        async def transcribe(self, pcm):
            self.attempts += 1
            if self.attempts == 1:
                raise SpeechError("Test provider failure")
            return Recognition("What is the rent at Cedar Court?")

    class FailedSynthesis:
        async def synthesize(self, text):
            raise SpeechError("Test provider failure")

    client.app.state.voice = replace(client.app.state.voice, transcriber=FailFirst(), synthesizer=FailedSynthesis())
    with client.websocket_connect(PATH) as socket:
        start(socket)
        say(socket)
        assert next_event(socket, "error")["code"] == "transcription_failed"
        say(socket)
        assert next_event(socket, "turn")["turn"]["action"]["name"] == "get_pricing"
        assert next_event(socket, "error")["code"] == "synthesis_failed"
        assert next_event(socket, "latency")["synthesis_ms"] is None


def test_voice_booking_requires_explicit_confirmation_and_replays_same_receipt(client):
    starts = (datetime.now(UTC) + timedelta(days=4)).replace(microsecond=0).isoformat()
    phrases = iter([
        f"Book a viewing for unit A-302 on {starts}; name: Voice Viewer; email: voice-viewer@example.com",
        "Yes, book it",
    ])

    class ScriptedSpeech:
        async def transcribe(self, pcm):
            return Recognition(next(phrases))

    client.app.state.voice = replace(client.app.state.voice, transcriber=ScriptedSpeech())
    with client.websocket_connect(PATH) as socket:
        start(socket)
        say(socket)
        pending = next_event(socket, "turn")["turn"]
        assert pending["appointment"] is None and pending["pending_confirmation"]
        finish_reply(socket)
        say(socket)
        assert next_event(socket, "turn")["turn"]["appointment"] is None
        finish_reply(socket)
        event = {"type": "confirm_viewing", "request_id": str(uuid4()),
                 "confirmation_id": pending["pending_confirmation"]["id"]}
        socket.send_json(event)
        confirmed = next_event(socket, "turn")["turn"]
        assert confirmed["appointment"]["status"] == "confirmed"
        socket.send_json(event)
        assert next_event(socket, "turn")["turn"] == confirmed


def test_cloud_speech_adapters_use_expected_transports():
    async def run():
        async def respond(request):
            if request.url.host == "api.deepgram.com":
                assert request.url.path == "/v1/listen"
                assert request.headers["authorization"] == "Token test-key"
                assert request.content.startswith(b"RIFF") and request.url.params["model"] == "nova-3"
                return Response(200, json={"results": {"channels": [{"alternatives": [{
                    "transcript": "hello", "confidence": 0.92, "words": [{"confidence": 0.88}],
                }]}]}})
            assert request.url.path == "/v1/text-to-speech/example"
            assert request.headers["xi-api-key"] == "test-key"
            assert json.loads(request.content)["text"] == "hello"
            return Response(200, content=b"fake-mp3")

        async with AsyncClient(transport=MockTransport(respond)) as client:
            recognition = await DeepgramTranscriber(client, "test-key", "nova-3").transcribe(VOICED)
            assert recognition == Recognition("hello", 0.88, 0.88)
            result = await ElevenLabsSynthesizer(client, "test-key", "example", "eleven_flash_v2_5").synthesize("hello")
            assert (result.mime_type, result.audio) == ("audio/mpeg", b"fake-mp3")

    asyncio.run(run())
