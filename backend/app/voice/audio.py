from collections import deque
from dataclasses import dataclass
from io import BytesIO
from math import sqrt
from struct import unpack
import wave

SAMPLE_RATE = 16_000
FRAME_MS = 20
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1_000
FRAME_BYTES = FRAME_SAMPLES * 2
END_SILENCE_FRAMES = 65
_PREVIEW_FRAMES = 50


@dataclass(frozen=True)
class Detection:
    started: bool = False
    utterance: bytes | None = None
    finished: bool = False
    preview: bytes | None = None
    voiced_ms: int = 0
    endpoint: str | None = None


class TurnDetector:
    """Collect mono signed 16-bit little-endian PCM with short pre-roll and silence hangover."""

    def __init__(self) -> None:
        self._noise = 0.0
        self.reset()

    def reset(self) -> None:
        self._recent: deque[bytes] = deque(maxlen=10)
        self._active: list[bytes] = []
        self._onset = 0
        self._voiced = 0
        self._silent = 0
        self._discarding = False

    def discard_until_silence(self) -> None:
        self.reset()
        self._discarding = True

    def feed(self, frame: bytes) -> Detection:
        if len(frame) != FRAME_BYTES:
            raise ValueError("Use 20 ms PCM16 frames at 16 kHz")
        samples = unpack(f"<{FRAME_SAMPLES}h", frame)
        level = sqrt(sum(sample * sample for sample in samples) / FRAME_SAMPLES)
        voiced = level >= max(350 if not self._active else 260, self._noise * 2.8)
        if self._discarding:
            self._silent = 0 if voiced else self._silent + 1
            if self._silent >= END_SILENCE_FRAMES:
                self.reset()
                return Detection(finished=True)
            return Detection()
        if not self._active:
            if not voiced:
                self._noise = self._noise * 0.95 + level * 0.05
            self._recent.append(frame)
            self._onset = self._onset + 1 if voiced else 0
            if self._onset == 3:
                self._active = list(self._recent)
                self._voiced = self._onset
                return Detection(started=True)
            return Detection()

        self._active.append(frame)
        self._voiced += int(voiced)
        self._silent = 0 if voiced else self._silent + 1
        if self._silent < END_SILENCE_FRAMES and len(self._active) < 750:
            preview = b"".join(self._active) if voiced and len(self._active) % _PREVIEW_FRAMES == 0 else None
            return Detection(preview=preview)

        # Keep a little trailing silence for the recognizer.
        frames = self._active[:len(self._active) - max(0, self._silent - 5)]
        voiced_ms = self._voiced * FRAME_MS
        endpoint = "silence" if self._silent >= END_SILENCE_FRAMES else "duration_limit"
        utterance = b"".join(frames) if voiced_ms >= 200 and endpoint == "silence" else None
        self.reset()
        return Detection(utterance=utterance, finished=True, voiced_ms=voiced_ms, endpoint=endpoint)


def wav_bytes(pcm: bytes) -> bytes:
    buffer = BytesIO()
    with wave.open(buffer, "wb") as file:
        file.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        file.writeframes(pcm)
    return buffer.getvalue()
