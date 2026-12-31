import asyncio
import os
from pathlib import Path

import pytest

from backend.app.voice.providers import FasterWhisperTranscriber
from backend.app.voice.recognition import rejection_reason
from backend.tests.voice_benchmark import edit_distance, read_corpus, split_utterances, words


def test_indian_english_fixtures_keep_mid_sentence_pauses_in_one_turn():
    fixtures = {name: pcm for name, _, pcm in read_corpus() if name.endswith("-pause")}
    assert len(fixtures) == 8
    for name, pcm in fixtures.items():
        assert len(list(split_utterances(pcm))) == 1, name


@pytest.mark.skipif(not os.environ.get("VOICE_TEST_WHISPER_MODEL"), reason="Set VOICE_TEST_WHISPER_MODEL to the local model")
def test_offline_recognizer_with_real_indian_english_fixture_audio():
    async def run():
        review = os.environ.get("VOICE_WHISPER_REVIEW_MODEL")
        recognizer = FasterWhisperTranscriber(
            Path(os.environ["VOICE_TEST_WHISPER_MODEL"]), cpu_threads=4, review_model=Path(review) if review else None
        )
        total_errors = 0
        total_words = 0
        paused_retries = 0
        for name, expected, pcm in read_corpus():
            utterance, = split_utterances(pcm)
            result = await recognizer.transcribe(utterance.utterance)
            actual = words(result.text)
            reason = rejection_reason(result, len(actual), utterance.voiced_ms, 0.68)
            if name.endswith("-pause"):
                paused_retries += reason is not None
            else:
                assert reason is None, name
            total_errors += edit_distance(words(expected), actual)
            total_words += len(words(expected))
        assert total_errors / total_words <= 0.08
        assert paused_retries <= 1

    asyncio.run(run())
