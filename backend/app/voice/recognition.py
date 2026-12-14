import re
from dataclasses import dataclass
from math import isfinite
from statistics import mean


@dataclass(frozen=True)
class Recognition:
    text: str
    confidence: float | None = None
    weakest_word: float | None = None

    @classmethod
    def from_words(cls, text: str, probabilities: list[float]) -> "Recognition":
        if probabilities and all(isfinite(value) and 0 <= value <= 1 for value in probabilities):
            return cls(text, float(mean(probabilities)), float(min(probabilities)))
        return cls(text)


def rejection_reason(
    recognition: Recognition, word_count: int, voiced_ms: int, minimum_confidence: float,
) -> str | None:
    if not word_count:
        return "no_speech"
    confidence = recognition.confidence
    if confidence is not None and (not isfinite(confidence) or confidence < minimum_confidence):
        return "low_confidence"
    if word_count == 1 and (voiced_ms >= 750 or (confidence is not None and confidence < 0.90)):
        return "ambiguous_short"
    if (recognition.weakest_word is not None and recognition.weakest_word < 0.25
            and confidence is not None and confidence < 0.84):
        return "low_confidence"
    return None


_SENSITIVE = re.compile(
    r"@|https?://|\d|\b(?:dot com|dot in|email|phone|mobile|password|passcode|secret|token|api key|"
    r"address|my name|name is|i am|i'm|upi|account number|credit card|otp)\b"
    r"|\b(?:(?:zero|oh|one|two|three|four|five|six|seven|eight|nine)\s+){3}"
    r"(?:zero|oh|one|two|three|four|five|six|seven|eight|nine)\b",
    re.IGNORECASE,
)


def diagnostic_text(text: str) -> str:
    """Omit the whole utterance when it resembles contact or credential information."""
    if _SENSITIVE.search(text):
        return "[redacted]"
    return text[:200]
