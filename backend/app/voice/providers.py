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
from backend.app.voice.recognition import Recognition


class SpeechError(Exception):
    """A speech provider could not complete a request."""


class RecognizerBusy(SpeechError):
    """All local decoding workers are occupied."""


class Transcriber(Protocol):
    async def transcribe(self, pcm: bytes) -> Recognition: ...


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
    async def transcribe(self, pcm: bytes) -> Recognition:
        return Recognition("What is the rent at Cedar Court?")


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

    async def transcribe(self, pcm: bytes) -> Recognition:
        return await asyncio.to_thread(self._recognize, pcm)

    def prepare(self) -> None:
        from vosk import Model

        with self._lock:
            if self._model is None:
                self._model = Model(str(self._model_path))

    async def preview(self, pcm: bytes) -> str:
        result = await asyncio.to_thread(self._recognize, pcm, partial=True)
        return result.text

    def _recognize(self, pcm: bytes, *, partial: bool = False) -> Recognition:
        slots = self._preview_slot if partial else self._slots
        if not slots.acquire(blocking=False):
            raise RecognizerBusy("The local recognizer is busy")
        try:
            from vosk import KaldiRecognizer

            self.prepare()
            recognizer = KaldiRecognizer(self._model, SAMPLE_RATE)
            recognizer.SetWords(not partial)
            segments = []
            for offset in range(0, len(pcm), 8_000):
                if recognizer.AcceptWaveform(pcm[offset:offset + 8_000]):
                    segments.append(json.loads(recognizer.Result()))
            if partial:
                segments.append({"text": json.loads(recognizer.PartialResult())["partial"]})
                return Recognition(" ".join(segment["text"] for segment in segments if segment["text"]))
            segments.append(json.loads(recognizer.FinalResult()))
            words = [item["conf"] for segment in segments for item in segment.get("result", [])]
            return Recognition.from_words(" ".join(segment["text"] for segment in segments if segment["text"]), words)
        except Exception as exc:
            raise SpeechError("The local recognizer could not transcribe the utterance") from exc
        finally:
            slots.release()


class FasterWhisperTranscriber:
    def __init__(self, model_path: Path, cpu_threads: int, review_model: Path | None = None) -> None:
        self._model_path = model_path
        self._cpu_threads = cpu_threads
        self._model = None
        self._lock = Lock()
        # The shared model has two workers. Keep each final decode independent.
        self._slots = BoundedSemaphore(2)
        self._preview_slot = BoundedSemaphore(1)
        self._review = FasterWhisperTranscriber(review_model, cpu_threads) if review_model else None

    @property
    def decode_passes(self) -> int:
        return 2 if self._review is not None else 1

    def prepare(self) -> None:
        from faster_whisper import WhisperModel

        with self._lock:
            if self._model is None:
                if not (self._model_path / "model.bin").is_file():
                    raise FileNotFoundError("The local Faster-Whisper model is missing")
                self._model = WhisperModel(str(self._model_path), device="cpu", compute_type="int8",
                                           cpu_threads=self._cpu_threads, num_workers=2, local_files_only=True)
        if self._review is not None:
            self._review.prepare()

    async def transcribe(self, pcm: bytes) -> Recognition:
        return await asyncio.to_thread(self._recognize, pcm, partial=False)

    async def preview(self, pcm: bytes) -> str:
        # A short question usually ends before a preview could be displayed.
        # Reserve the decoder for final speech unless the caller keeps speaking.
        if not 3 <= len(pcm) / (2 * SAMPLE_RATE) < 4:
            return ""
        # A buffered burst may already contain the endpoint. Let the socket
        # cancel stale previews before they occupy a non-cancellable CPU worker.
        await asyncio.sleep(0.1)
        result = await asyncio.to_thread(self._recognize, pcm, partial=True)
        return result.text

    def _recognize(self, pcm: bytes, *, partial: bool) -> Recognition:
        import numpy as np

        slots = self._preview_slot if partial else self._slots
        if not slots.acquire(blocking=False):
            raise RecognizerBusy("The local recognizer is busy")
        try:
            self.prepare()
            samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
            segments, _ = self._model.transcribe(
                samples, language="en", beam_size=1 if partial else 5, word_timestamps=not partial,
                condition_on_previous_text=False, temperature=0, vad_filter=True,
                vad_parameters={"min_speech_duration_ms": 180, "speech_pad_ms": 240},
            )
            decoded = list(segments)
            text = " ".join(segment.text.strip() for segment in decoded)
            probabilities = [word.probability for segment in decoded for word in (segment.words or ())]
            result = Recognition.from_words(text, probabilities)
            # A weak onset can merge words. An isolated moderate score within
            # an otherwise confident sentence does not warrant a second pass.
            if (self._review is not None and len(probabilities) >= 3 and result.confidence is not None
                    and result.confidence >= 0.68 and result.weakest_word is not None
                    and result.weakest_word < 0.60
                    and (probabilities[0] < 0.60 or result.weakest_word < 0.50 or result.confidence < 0.85)):
                # The primary admission slot remains held throughout the review.
                # The review model has its own two workers and needs no extra lock.
                return result.with_review(self._review._recognize(pcm, partial=False))
            return result
        except SpeechError:
            raise
        except Exception as exc:
            raise SpeechError("The local recognizer could not transcribe the utterance") from exc
        finally:
            slots.release()


class DeepgramTranscriber:
    def __init__(self, client: AsyncClient, key: str, model: str, language: str = "en") -> None:
        self._client, self._key, self._model, self._language = client, key, model, language

    async def transcribe(self, pcm: bytes) -> Recognition:
        try:
            response = await self._client.post(
                "https://api.deepgram.com/v1/listen",
                params={"model": self._model, "language": self._language, "smart_format": "true"},
                headers={"Authorization": f"Token {self._key}", "Content-Type": "audio/wav"},
                content=wav_bytes(pcm),
            )
            response.raise_for_status()
            result = response.json()["results"]["channels"][0]["alternatives"][0]
            transcript = result["transcript"]
            if not isinstance(transcript, str):
                raise TypeError("Expected a transcript string")
            probabilities = [word["confidence"] for word in result.get("words", []) if "confidence" in word]
            return Recognition.from_words(transcript, probabilities or
                                          ([result["confidence"]] if "confidence" in result else []))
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
    elif settings.voice_stt_provider == "faster_whisper":
        stt = FasterWhisperTranscriber(
            settings.voice_whisper_model, settings.voice_whisper_cpu_threads, settings.voice_whisper_review_model
        )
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
