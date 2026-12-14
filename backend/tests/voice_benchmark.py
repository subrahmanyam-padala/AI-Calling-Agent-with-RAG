"""Compare local STT engines on the bundled synthetic Indian English corpus."""

import argparse
import asyncio
import io
import json
import re
import statistics
import threading
import time
import wave
from pathlib import Path
from zipfile import ZipFile

from backend.app.voice.audio import FRAME_BYTES, SAMPLE_RATE, TurnDetector
from backend.app.voice.providers import FasterWhisperTranscriber, VoskTranscriber
from backend.app.voice.recognition import rejection_reason

CORPUS = Path(__file__).with_name("data") / "indian_english_stt.zip"


def words(text: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+", text.casefold())
    return ["two" if token == "2" else token for token in tokens]


def edit_distance(reference: list[str], decoded: list[str]) -> int:
    prior = list(range(len(decoded) + 1))
    for index, expected in enumerate(reference, start=1):
        row = [index]
        for column, actual in enumerate(decoded, start=1):
            row.append(min(row[-1] + 1, prior[column] + 1, prior[column - 1] + (actual != expected)))
        prior = row
    return prior[-1]


def read_corpus(path: Path = CORPUS) -> list[tuple[str, str, bytes]]:
    with ZipFile(path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        clips = []
        for name, reference in manifest.items():
            with wave.open(io.BytesIO(archive.read(f"{name}.wav"))) as audio:
                assert (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) == (SAMPLE_RATE, 1, 2)
                clips.append((name, reference, audio.readframes(audio.getnframes())))
        return clips


def split_utterances(pcm: bytes):
    detector = TurnDetector()
    padded = bytes(10 * FRAME_BYTES) + pcm + bytes(100 * FRAME_BYTES)
    for offset in range(0, len(padded) - FRAME_BYTES + 1, FRAME_BYTES):
        detection = detector.feed(padded[offset:offset + FRAME_BYTES])
        if detection.utterance:
            yield detection


async def benchmark(args) -> dict:
    import psutil

    process = psutil.Process()
    idle_rss = process.memory_info().rss
    peak_rss = idle_rss
    finished = threading.Event()

    def monitor() -> None:
        nonlocal peak_rss
        while not finished.wait(0.05):
            peak_rss = max(peak_rss, process.memory_info().rss)

    sampler = threading.Thread(target=monitor, daemon=True)
    sampler.start()
    provider = (VoskTranscriber(args.model) if args.provider == "vosk" else
                FasterWhisperTranscriber(args.model, args.threads))
    cases = []
    try:
        started = time.perf_counter()
        provider.prepare()
        load_ms = round((time.perf_counter() - started) * 1000)
        loaded_rss = process.memory_info().rss
        for name, reference, pcm in read_corpus():
            segments = list(split_utterances(pcm))
            timer = time.perf_counter()
            results = [await provider.transcribe(item.utterance) for item in segments]
            decode_ms = round((time.perf_counter() - timer) * 1000)
            observed = " ".join(result.text for result in results)
            accepted = [
                result.text for item, result in zip(segments, results, strict=True)
                if rejection_reason(result, len(words(result.text)), item.voiced_ms, args.confidence) is None
            ]
            cases.append({
                "clip": name, "reference": reference, "recognized": observed, "accepted": accepted,
                "segments": len(segments), "decode_ms": decode_ms,
                "audio_ms": round(len(pcm) * 500 / SAMPLE_RATE),
                "confidences": [round(result.confidence, 3) if result.confidence is not None else None for result in results],
                "edits": edit_distance(words(reference), words(observed)), "words": len(words(reference)),
            })
    finally:
        finished.set()
        sampler.join()
    clean = [case for case in cases if not case["clip"].endswith("-pause")]
    paused = [case for case in cases if case["clip"].endswith("-pause")]
    mb = 1024 * 1024
    return {
        "provider": args.provider, "model": args.model.name, "load_ms": load_ms,
        "rss_mib_after_load": round(loaded_rss / mb), "rss_mib_peak": round(peak_rss / mb),
        "rss_mib_growth": round((peak_rss - idle_rss) / mb),
        "clean_wer": round(sum(case["edits"] for case in clean) / sum(case["words"] for case in clean), 4),
        "clean_exact": sum(case["edits"] == 0 for case in clean),
        "single_turn_paused": sum(case["segments"] == 1 for case in paused),
        "paused_wer": round(sum(case["edits"] for case in paused) / sum(case["words"] for case in paused), 4),
        "median_clean_decode_ms": statistics.median(case["decode_ms"] for case in clean),
        "max_clean_decode_ms": max(case["decode_ms"] for case in clean),
        "cases": cases,
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("provider", choices=("vosk", "faster_whisper"))
    cli.add_argument("model", type=Path)
    cli.add_argument("--threads", type=int, default=4)
    cli.add_argument("--confidence", type=float, default=0.68)
    print(json.dumps(asyncio.run(benchmark(cli.parse_args())), indent=2))
