import asyncio
import re
from base64 import b64encode
from contextlib import suppress
from dataclasses import dataclass
from time import perf_counter
from uuid import UUID, uuid4

from fastapi import WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from backend.app.agent.schemas import TurnRequest
from backend.app.agent.service import ConversationAgent, end_conversation
from backend.app.core.access import RateLimits
from backend.app.core.errors import ApiError
from backend.app.core.logging import logger
from backend.app.db.models import VoiceTiming
from backend.app.voice.audio import FRAME_MS, SAMPLE_RATE, TurnDetector
from backend.app.voice.protocol import CONSENT_VERSION, CONTROLS, Confirm, PlaybackDone, Start
from backend.app.voice.providers import (
    FasterWhisperTranscriber, PreviewTranscriber, RecognizerBusy, Speech, SpeechError, Synthesizer, Transcriber,
)
from backend.app.voice.recognition import Recognition, diagnostic_text, rejection_reason
from backend.app.voice.storage import CallSnapshot, ConnectedCall, call_snapshot, connect_call

SPEECH_TIMEOUT = 12


@dataclass(frozen=True)
class VoiceRuntime:
    sessions: sessionmaker[Session]
    agent: ConversationAgent
    transcriber: Transcriber | None
    synthesizer: Synthesizer
    profile: str
    active: set[UUID]
    rates: RateLimits
    stt_model: str | None = None
    minimum_confidence: float = 0.68
    log_transcript_text: bool = False


@dataclass(frozen=True)
class AudioJob:
    request_id: UUID
    pcm: bytes
    generation: int
    epoch: int
    endpoint_at: float
    voiced_ms: int


class VoiceSocket:
    def __init__(self, socket: WebSocket, runtime: VoiceRuntime) -> None:
        self.socket = socket
        self.runtime = runtime
        self.detector = TurnDetector()
        self.jobs: asyncio.Queue[AudioJob | Confirm] = asyncio.Queue(maxsize=1)
        self.send_lock = asyncio.Lock()
        self.paused = False
        self.ending = False
        self.epoch = 0
        self.generation = 0
        self.playing: UUID | None = None
        self.active_turn: asyncio.Task | None = None
        self.preview_task: asyncio.Task | None = None
        self.utterance_id: UUID | None = None
        self.preview_text = ""
        self.call: ConnectedCall

    async def run(self) -> None:
        await self.socket.accept()
        try:
            event = await asyncio.wait_for(self.socket.receive(), timeout=10)
            if event["type"] == "websocket.disconnect":
                return
            start = Start.model_validate_json((event.get("text") or "")[:2048])
            if not start.consent or start.consent_version != CONSENT_VERSION:
                raise ApiError(403, "consent_required", "Accept the current voice disclosure before starting a call.")
            if start.provider_profile != self.runtime.profile:
                raise ApiError(409, "consent_changed", "The speech configuration changed. Reload and review the voice disclosure.")
            self.call = await asyncio.to_thread(self._connect, start)
            if self.call.id in self.runtime.active:
                raise ApiError(409, "call_busy", "The previous connection is still closing. Try reconnecting.")
        except ValidationError as exc:
            if any(error["loc"][:1] == ("capture",) for error in exc.errors()):
                await self._reject("invalid_audio_format", "Use 16 kHz mono PCM16 microphone audio.")
            else:
                await self._reject("consent_required", "Start with a valid consent message.")
            return
        except TimeoutError:
            await self._reject("consent_required", "Start with a valid consent message.")
            return
        except ApiError as exc:
            await self._reject(exc.code, str(exc), 1013 if exc.code == "call_busy" else 1008)
            return
        except Exception:
            await self._reject("voice_unavailable", "The voice session could not be opened.", 1011)
            return

        self.runtime.active.add(self.call.id)
        capture = start.capture
        logger.info("voice_capture_format", extra={"fields": {
            "conversation_id": str(self.call.id), "sample_rate": SAMPLE_RATE, "channels": 1, "frame_ms": FRAME_MS,
            "encoding": "pcm_s16le", "device_sample_rate": capture.device_sample_rate if capture else None,
            "echo_cancellation": capture.echo_cancellation if capture else None,
        }})
        self.paused = start.paused
        worker = None
        try:
            snapshot = await asyncio.to_thread(self._snapshot)
            await self._send("session", conversation_id=str(self.call.id), resume_token=self.call.token,
                             history=snapshot.history, pending_confirmation=snapshot.proposal, paused=self.paused)
            worker = asyncio.create_task(self._work())
            await self._receive()
        except (WebSocketDisconnect, OSError):
            pass
        except ApiError as exc:
            await self._reject(exc.code, str(exc))
        finally:
            try:
                self._stop_preview()
                if worker is not None:
                    worker.cancel()
                    with suppress(asyncio.CancelledError, WebSocketDisconnect, OSError):
                        await worker
                if self.active_turn is not None:
                    with suppress(Exception):
                        await asyncio.shield(self.active_turn)
            finally:
                self.runtime.active.discard(self.call.id)

    def _connect(self, start: Start) -> ConnectedCall:
        with self.runtime.sessions() as db:
            return connect_call(db, start, self.runtime.profile)

    def _snapshot(self) -> CallSnapshot:
        with self.runtime.sessions() as db:
            return call_snapshot(db, self.call.id)

    async def _receive(self) -> None:
        while True:
            event = await self.socket.receive()
            if event["type"] == "websocket.disconnect":
                return
            if (frame := event.get("bytes")) is not None:
                if not self.paused and self.playing is None:
                    await self._audio(frame)
                continue

            try:
                message = event.get("text") or ""
                control = CONTROLS.validate_json(message if len(message) <= 2048 else "")
            except ValidationError:
                await self._error("invalid_event", "The voice control message is invalid.")
                continue

            if isinstance(control, PlaybackDone):
                if self.playing == control.request_id:
                    self.playing = None
                    self._reset_audio()
                    if not self.paused and not self.ending:
                        await self._send("state", status="listening")
                continue
            if isinstance(control, Confirm):
                if self.paused:
                    await self._error("call_paused", "Resume the call before confirming a viewing.")
                else:
                    await self._enqueue(control)
                continue
            if control.type == "end":
                if await self._end():
                    return
            elif control.type == "pause":
                await self._pause()
                await self._send("state", status="paused")
            elif control.type == "reset_audio":
                self._reset_audio()
                self.detector.discard_until_silence()
                await self._error("audio_interrupted", "Some microphone audio was lost. Pause briefly, then repeat your question.")
            else:
                self.paused = False
                await self._send("state", status="listening")

    async def _audio(self, frame: bytes) -> None:
        try:
            detection = self.detector.feed(frame)
        except ValueError:
            await self._error("invalid_audio", "Send 20 ms frames of 16 kHz mono PCM16 audio.")
            return
        if detection.started:
            self.utterance_id = uuid4()
            self.preview_text = ""
            await self._interrupt()
            await self._send("state", status="speech_detected")
        if detection.finished:
            request_id, self.utterance_id = self.utterance_id, None
            self._stop_preview()
            if detection.utterance and request_id:
                await self._enqueue(AudioJob(request_id, detection.utterance, self.generation, self.epoch,
                                             perf_counter(), detection.voiced_ms))
            elif request_id and detection.endpoint == "duration_limit":
                await self._failed_stage("speech_too_long", "That turn reached the recording limit. Please repeat it in a shorter sentence.")
            elif request_id and detection.voiced_ms:
                await self._failed_stage("speech_too_short", "I heard a brief sound. Please repeat your full question.")
            else:
                await self._send("state", status="listening")
        elif (detection.preview and self.utterance_id and self.preview_task is None
              and isinstance(self.runtime.transcriber, PreviewTranscriber)):
            self.preview_task = asyncio.create_task(
                self._preview(self.runtime.transcriber, detection.preview, self.utterance_id)
            )

    async def _preview(self, transcriber: PreviewTranscriber, pcm: bytes, request_id: UUID) -> None:
        try:
            text = " ".join((await transcriber.preview(pcm)).split())[:1000]
            async with self.send_lock:
                if text and text != self.preview_text and self.utterance_id == request_id and not self.paused:
                    self.preview_text = text
                    await self.socket.send_json({"type": "transcript_partial", "request_id": str(request_id), "text": text})
        except (SpeechError, WebSocketDisconnect, OSError):
            return
        finally:
            if self.preview_task is asyncio.current_task():
                self.preview_task = None

    def _stop_preview(self) -> None:
        if self.preview_task is not None:
            self.preview_task.cancel()
            self.preview_task = None

    def _reset_audio(self) -> None:
        self.utterance_id = None
        self.detector.reset()
        self._stop_preview()

    async def _enqueue(self, job: AudioJob | Confirm) -> None:
        if self.runtime.rates.consume(str(self.call.id), "voice_turn", 40):
            await self._error("rate_limited", "Too many voice turns. Try again shortly.")
            return
        try:
            self.jobs.put_nowait(job)
        except asyncio.QueueFull:
            await self._error("voice_busy", "The agent is still processing audio. Please try again in a moment.")

    async def _pause(self) -> None:
        self.paused = True
        self.epoch += 1
        self._reset_audio()
        while not self.jobs.empty():
            self.jobs.get_nowait()
        await self._interrupt()

    async def _interrupt(self) -> None:
        self.generation += 1
        if self.playing is not None:
            request_id = self.playing
            self.playing = None
            await self._send("interrupted", request_id=str(request_id))

    async def _work(self) -> None:
        while True:
            job = await self.jobs.get()
            await self._process(job)

    async def _process(self, job: AudioJob | Confirm) -> None:
        transcription_ms = None
        if isinstance(job, AudioJob):
            endpoint_at = job.endpoint_at
            generation = job.generation
            request_id = job.request_id
            await self._send("state", status="transcribing")
            started = perf_counter()
            try:
                if self.runtime.transcriber is None:
                    raise SpeechError("Speech recognition is disabled")
                transcriber = self.runtime.transcriber
                passes = transcriber.decode_passes if isinstance(transcriber, FasterWhisperTranscriber) else 1
                result = await asyncio.wait_for(transcriber.transcribe(job.pcm), timeout=SPEECH_TIMEOUT * passes)
                message = " ".join(result.text.split())
            except RecognizerBusy:
                self._log_recognition(job, _elapsed(started), "recognizer_busy")
                await self._failed_stage("voice_busy", "The speech recognizer is busy. Please try again shortly.", job.epoch)
                return
            except (SpeechError, TimeoutError, AttributeError, TypeError):
                self._log_recognition(job, _elapsed(started), "provider_error")
                await self._failed_stage("transcription_failed", "Speech recognition could not process that audio. Please try again.", job.epoch)
                return
            if job.epoch != self.epoch:
                return
            transcription_ms = _elapsed(started)
            word_count = len(re.findall(r"[^\W_]+", message))
            reason = rejection_reason(result, word_count, job.voiced_ms, self.runtime.minimum_confidence)
            if reason:
                self._log_recognition(job, transcription_ms, reason, result, word_count)
                code = "no_speech" if reason == "no_speech" else "transcript_uncertain"
                prompt = ("Please finish your question and say it again." if reason == "incomplete"
                          else "I couldn't make out your full question. Please repeat it.")
                await self._failed_stage(code, prompt, job.epoch)
                return
            try:
                request = TurnRequest(request_id=request_id, message=message)
            except ValidationError:
                self._log_recognition(job, transcription_ms, "invalid_text", result, word_count)
                await self._failed_stage("invalid_transcript", "Please try a shorter spoken question.", job.epoch)
                return
            self._log_recognition(job, transcription_ms, "accepted", result, word_count, request.message)
        else:
            endpoint_at = perf_counter()
            generation = self.generation
            request_id = job.request_id
            request = TurnRequest(request_id=request_id, message="confirm", confirmation_id=job.confirmation_id)

        if self.paused:
            return
        await self._send("transcript", request_id=str(request_id), text=request.message)
        started = perf_counter()
        task = asyncio.create_task(asyncio.to_thread(self._agent_turn, request))
        self.active_turn = task
        try:
            turn = await asyncio.shield(task)
        except Exception:
            await self._failed_stage("agent_failed", "The agent could not complete that turn. Please try again.")
            return
        finally:
            if task.done():
                self.active_turn = None
        agent_ms = _elapsed(started)
        if self.ending:
            return
        await self._send("turn", turn=turn.model_dump(mode="json"))

        synthesis_ms = None
        if not self.paused and generation == self.generation:
            started = perf_counter()
            try:
                speech = await asyncio.wait_for(self.runtime.synthesizer.synthesize(turn.reply), timeout=SPEECH_TIMEOUT)
                if speech.audio is not None:
                    synthesis_ms = _elapsed(started)
                await self._speech(request_id, generation, turn.reply, speech)
            except (SpeechError, TimeoutError):
                if not self.paused and generation == self.generation:
                    await self._error("synthesis_failed", "The reply is available in the transcript. Audio playback could not be generated.")

        fields = {"transcription_ms": transcription_ms, "agent_ms": agent_ms, "synthesis_ms": synthesis_ms,
                  "total_ms": _elapsed(endpoint_at)}
        logger.info("voice_turn_latency", extra={"fields": {**fields, "request_id": str(request_id)}})
        try:
            await asyncio.to_thread(self._save_timing, request_id, fields)
        except Exception as exc:
            logger.warning("voice_timing_failed", extra={"fields": {"error_type": type(exc).__name__}})
        if not self.ending:
            await self._send("latency", request_id=str(request_id), **fields)
            if not self.paused and generation == self.generation and self.playing is None:
                await self._send("state", status="listening")

    def _agent_turn(self, request: TurnRequest):
        with self.runtime.sessions() as db:
            return self.runtime.agent.turn(db, self.call.id, request, channel="browser_voice")

    def _log_recognition(
        self, job: AudioJob, duration_ms: float, decision: str, result: Recognition | None = None,
        words: int = 0, submitted_text: str | None = None,
    ) -> None:
        fields = {
            "conversation_id": str(self.call.id), "request_id": str(job.request_id),
            "provider": self.runtime.profile.split(",", 1)[0], "model": self.runtime.stt_model,
            "sample_rate": SAMPLE_RATE, "channels": 1, "encoding": "pcm_s16le",
            "audio_ms": round(len(job.pcm) * 500 / SAMPLE_RATE), "voiced_ms": job.voiced_ms,
            "decode_ms": duration_ms, "result_words": words, "decision": decision,
            "confidence": result.confidence if result else None, "weakest_word": result.weakest_word if result else None,
        }
        if self.runtime.log_transcript_text and result is not None:
            fields["recognition_text"] = diagnostic_text(result.text)
            if submitted_text is not None:
                fields["submitted_text"] = diagnostic_text(submitted_text)
        logger.info("voice_recognition", extra={"fields": fields})

    def _save_timing(self, request_id: UUID, fields: dict) -> None:
        with self.runtime.sessions.begin() as db:
            db.execute(insert(VoiceTiming).values(conversation_id=self.call.id, request_id=request_id, **fields)
                       .on_conflict_do_nothing())

    async def _end(self) -> bool:
        self.ending = True
        await self._pause()
        if self.active_turn:
            with suppress(Exception):
                await asyncio.shield(self.active_turn)
        try:
            result = await asyncio.to_thread(self._end_conversation)
        except Exception:
            self.ending = False
            await self._error("end_failed", "The call could not be closed. Please try End call again.")
            return False
        await self._send("ended", summary=result.summary)
        await self.socket.close(1000)
        return True

    def _end_conversation(self):
        with self.runtime.sessions() as db:
            return end_conversation(db, self.call.id, channel="browser_voice")

    async def _failed_stage(self, code: str, message: str, epoch: int | None = None) -> None:
        if not self.ending and (epoch is None or epoch == self.epoch):
            await self._error(code, message)
            if not self.paused:
                await self._send("state", status="listening")

    async def _speech(self, request_id: UUID, generation: int, text: str, speech: Speech) -> None:
        async with self.send_lock:
            if self.paused or generation != self.generation:
                return
            self._reset_audio()
            self.playing = request_id
            await self.socket.send_json({
                "type": "speech", "request_id": str(request_id), "text": text, "mime_type": speech.mime_type,
                "audio": b64encode(speech.audio).decode("ascii") if speech.audio else None,
            })

    async def _send(self, event: str, **fields) -> None:
        async with self.send_lock:
            await self.socket.send_json({"type": event, **fields})

    async def _error(self, code: str, message: str) -> None:
        await self._send("error", code=code, message=message)

    async def _reject(self, code: str, message: str, close_code: int = 1008) -> None:
        await self._error(code, message)
        await self.socket.close(close_code)


def _elapsed(started: float) -> float:
    return round((perf_counter() - started) * 1000, 2)
