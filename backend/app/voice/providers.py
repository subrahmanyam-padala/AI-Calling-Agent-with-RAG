import asyncio
import json
from dataclasses import dataclass
from math import pi, sin
from pathlib import Path
from struct import pack
from threading import BoundedSemaphore, Lock
from typing import Protocol, runtime_checkable

from httpx2 import AsyncClient, HTTPError

from backend.app.core.config import Settings
from backend.app.voice.audio import SAMPLE_RATE, wav_bytes


class SpeechError(Exception):
    """A speech provider could not complete a request."""


class Transcriber(Protocol):
    async def transcribe(self, pcm: bytes) -> str: ...


@runtime_checkable
class PreviewTranscriber(Protocol):
    async def preview(self, pcm: bytes) -> str: ...


@dataclass(frozen=True)
class Speech:
    mime_type: str | None = None
    audio: bytes | None = None


class Synthesizer(Protocol):
    async def synthesize(self, text: str) -> Speech: ...


class MockTranscriber:
    async def transcribe(self, pcm: bytes) -> str:
        return "What is the rent at Cedar Court?"


class BrowserSynthesizer:
    async def synthesize(self, text: str) -> Speech:
        return Speech()


class MockSynthesizer:
    def __init__(self) -> None:
        # A soft test tone that exercises the same audio playback path as a cloud clip.
        pcm = b"".join(pack("<h", int(2500 * sin(2 * pi * 440 * sample / SAMPLE_RATE)))
                       for sample in range(SAMPLE_RATE // 3))
        self._clip = Speech("audio/wav", wav_bytes(pcm))

    async def synthesize(self, text: str) -> Speech:
        return self._clip


class VoskTranscriber:
    def __init__(self, model_path: Path) -> None:
        self._model_path = model_path
        self._model = None
        self._lock = Lock()
        self._slots = BoundedSemaphore(2)
        self._preview_slot = BoundedSemaphore(1)

    async def transcribe(self, pcm: bytes) -> str:
        return await asyncio.to_thread(self._recognize, pcm)

    def prepare(self) -> None:
        from vosk import Model

        with self._lock:
            if self._model is None:
                self._model = Model(str(self._model_path))

    async def preview(self, pcm: bytes) -> str:
        return await asyncio.to_thread(self._recognize, pcm, partial=True)

    def _recognize(self, pcm: bytes, *, partial: bool = False) -> str:
        slots = self._preview_slot if partial else self._slots
        if not slots.acquire(blocking=False):
            raise SpeechError("The local recognizer is busy")
        try:
            from vosk import KaldiRecognizer

            self.prepare()
            recognizer = KaldiRecognizer(self._model, SAMPLE_RATE)
            segments = []
            for offset in range(0, len(pcm), 8_000):
                if recognizer.AcceptWaveform(pcm[offset:offset + 8_000]):
                    segments.append(json.loads(recognizer.Result())["text"])
            if partial:
                segments.append(json.loads(recognizer.PartialResult())["partial"])
            else:
                segments.append(json.loads(recognizer.FinalResult())["text"])
            return " ".join(segment for segment in segments if segment)
        except Exception as exc:
            raise SpeechError("The local recognizer could not transcribe the utterance") from exc
        finally:
            slots.release()


class DeepgramTranscriber:
    def __init__(self, client: AsyncClient, key: str, model: str, language: str = "en") -> None:
        self._client, self._key, self._model, self._language = client, key, model, language

    async def transcribe(self, pcm: bytes) -> str:
        try:
            response = await self._client.post(
                "https://api.deepgram.com/v1/listen",
                params={"model": self._model, "language": self._language, "smart_format": "true"},
                headers={"Authorization": f"Token {self._key}", "Content-Type": "audio/wav"},
                content=wav_bytes(pcm),
            )
            response.raise_for_status()
            transcript = response.json()["results"]["channels"][0]["alternatives"][0]["transcript"]
            if not isinstance(transcript, str):
                raise TypeError("Expected a transcript string")
            return transcript
        except (HTTPError, ValueError, TypeError, KeyError, IndexError) as exc:
            raise SpeechError("Deepgram could not transcribe the utterance") from exc


class ElevenLabsSynthesizer:
    def __init__(self, client: AsyncClient, key: str, voice_id: str, model: str) -> None:
        self._client, self._key, self._voice_id, self._model = client, key, voice_id, model

    async def synthesize(self, text: str) -> Speech:
        try:
            async with self._client.stream(
                "POST", f"https://api.elevenlabs.io/v1/text-to-speech/{self._voice_id}",
                params={"output_format": "mp3_44100_128"},
                headers={"xi-api-key": self._key, "Accept": "audio/mpeg"},
                json={"text": text, "model_id": self._model},
            ) as response:
                response.raise_for_status()
                audio = bytearray()
                async for chunk in response.aiter_bytes():
                    audio.extend(chunk)
                    if len(audio) > 2 * 1024 * 1024:
                        raise SpeechError("The synthesized reply exceeded the clip limit")
        except HTTPError as exc:
            raise SpeechError("ElevenLabs could not synthesize the reply") from exc
        if not audio:
            raise SpeechError("ElevenLabs returned empty audio")
        return Speech("audio/mpeg", bytes(audio))


def speech_providers(settings: Settings, client: AsyncClient) -> tuple[Transcriber | None, Synthesizer]:
    stt: Transcriber | None = None
    if settings.voice_stt_provider == "mock":
        stt = MockTranscriber()
    elif settings.voice_stt_provider == "vosk":
        stt = VoskTranscriber(settings.voice_vosk_model)
    elif settings.voice_stt_provider == "deepgram" and settings.deepgram_api_key:
        stt = DeepgramTranscriber(client, settings.deepgram_api_key.get_secret_value(), settings.deepgram_model,
                                  settings.deepgram_language)

    tts: Synthesizer = BrowserSynthesizer()
    if settings.voice_tts_provider == "mock":
        tts = MockSynthesizer()
    elif settings.voice_tts_provider == "elevenlabs" and settings.elevenlabs_api_key:
        tts = ElevenLabsSynthesizer(
            client, settings.elevenlabs_api_key.get_secret_value(), settings.elevenlabs_voice_id, settings.elevenlabs_model,
        )
    return stt, tts
