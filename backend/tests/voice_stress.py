"""Run the 39 synthetic speech cases from the project audit."""

import asyncio
import json
import sys
from pathlib import Path
from time import perf_counter

import numpy as np

from backend.app.voice.providers import FasterWhisperTranscriber
from backend.app.voice.recognition import rejection_reason
from backend.tests.voice_benchmark import read_corpus, split_utterances, words

FIXTURES = Path(__file__).with_name("data") / "voice_stress.zip"


def samples():
    # Original clips are synthetic, 16 kHz mono PCM. Noise is reproducible.
    rng = np.random.default_rng(42)
    clips = read_corpus(FIXTURES)
    for name, phrase, pcm in clips:
        policy = {"3": "short", "4": "unfinished"}.get(name[-1], "exact")
        yield name, phrase, pcm, policy

    by_name = {name: (phrase, pcm) for name, phrase, pcm in clips}
    for name in ("Heera-0", "Heera-5", "Ravi-0", "Ravi-1"):
        phrase, pcm = by_name[name]
        signal = np.frombuffer(pcm, dtype="<i2").astype(float)
        noise = rng.standard_normal(len(signal)) * np.sqrt(np.mean(signal**2))
        for db in (20, 10, 0):
            mixed = signal + noise / (10 ** (db / 20))
            yield f"{name}-noise-{db}", phrase, np.clip(mixed, -32768, 32767).astype("<i2").tobytes(), "noisy"
    for name, rms in (("silence", 0), ("quiet-noise", 120), ("crowded-noise", 1000)):
        yield name, "", rng.normal(0, rms, 48000).astype("<i2").tobytes(), "silence"


async def evaluate(model: Path, review: Path):
    provider = FasterWhisperTranscriber(model, 4, review)
    provider.prepare()
    results = []
    for name, reference, pcm, policy in samples():
        turns = list(split_utterances(pcm))
        started = perf_counter()
        recognized = [await provider.transcribe(turn.utterance) for turn in turns]
        ms = round((perf_counter() - started) * 1000)
        decisions = [
            rejection_reason(result, len(words(result.text)), turn.voiced_ms, 0.68) or "accepted"
            for turn, result in zip(turns, recognized, strict=True)
        ]
        text = " ".join(result.text for result in recognized)
        exact = words(reference) == words(text)
        if policy == "exact":
            passed = exact and decisions == ["accepted"]
        elif policy == "noisy":
            passed = bool(decisions) and ("accepted" not in decisions or (exact and decisions == ["accepted"]))
        elif policy == "unfinished":
            passed = decisions == ["incomplete"]
        elif policy == "short":
            passed = bool(decisions) and "accepted" not in decisions
        else:
            passed = "accepted" not in decisions
        results.append({
            "clip": name, "reference": reference, "text": text, "policy": policy, "exact": exact,
            "decisions": decisions, "passed": passed, "ms": ms,
        })
    return results


if __name__ == "__main__":
    results = asyncio.run(evaluate(Path(sys.argv[1]), Path(sys.argv[2])))
    for result in results:
        print(json.dumps(result))
    sys.exit(not all(result["passed"] for result in results))
