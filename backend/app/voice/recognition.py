import re
from dataclasses import dataclass, replace
from math import isfinite
from statistics import mean

_UNFINISHED = re.compile(
    r"\b(?:would like|want|need|intend|plan|have|going|trying|hoping|about|able|supposed) to[.?!, ]*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Recognition:
    text: str
    confidence: float | None = None
    weakest_word: float | None = None
    corroborated: bool = False

    @classmethod
    def from_words(cls, text: str, probabilities: list[float]) -> "Recognition":
        if probabilities and all(isfinite(value) and 0 <= value <= 1 for value in probabilities):
            return cls(text, float(mean(probabilities)), float(min(probabilities)))
        return cls(text)

    def with_review(self, review: "Recognition") -> "Recognition":
        # Word timestamps can lower individual probabilities around a pause.
        # Independent agreement on all words is stronger evidence than either
        # alignment alone. Preserve the selected decoder's actual scores.
        if self.confidence is None or review.confidence is None:
            return review
        tokens = re.findall(r"[^\W_]+", self.text.casefold())
        if tokens and tokens == re.findall(r"[^\W_]+", review.text.casefold()):
            best = max((self, review), key=lambda item: item.confidence)
            return replace(best, corroborated=min(self.confidence, review.confidence) >= 0.75)
        return review


def rejection_reason(
    recognition: Recognition, word_count: int, voiced_ms: int, minimum_confidence: float,
) -> str | None:
    if not word_count:
        return "no_speech"
    if _UNFINISHED.search(recognition.text):
        return "incomplete"
    confidence = recognition.confidence
    if confidence is not None and (not isfinite(confidence) or confidence < minimum_confidence):
        return "low_confidence"
    if word_count == 1 and (voiced_ms >= 750 or (confidence is not None and confidence < 0.90)):
        return "ambiguous_short"
    if (not recognition.corroborated and recognition.weakest_word is not None and confidence is not None
            and ((recognition.weakest_word < 0.35 and confidence < 0.84)
                 or (recognition.weakest_word < 0.60 and confidence < 0.80))):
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
