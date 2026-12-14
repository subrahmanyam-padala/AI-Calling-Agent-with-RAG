# Speech recognition investigation

## What produced the incorrect turns

The local database contained one finalized browser turn for “top” and one for “joke.” Both reached intent classification. The old server already kept draft messages separate from final speech. It accepted every nonempty recognition result without checking whether the words covered the captured speech or whether the recognizer was uncertain.

Edge reported a 48 kHz mono microphone and a 16 kHz AudioContext. The worklet emitted 640-byte frames, equivalent to 20 ms of one-channel signed 16-bit little-endian PCM at 16 kHz. The browser was already resampling the device stream. Vosk was decoding at 16 kHz, with the expected small Indian English model `vosk-model-small-en-in-0.4`. Test clips with complete captures still produced substitutions such as “wind” for “rent.”

The old end detector split all eight test clips with a one-second mid-sentence pause. It also allowed only 120 ms of detected speech to reach recognition. The browser had echo cancellation enabled, but its microphone track stayed on during synthesis. The browser probe observed 15 PCM frames reach the WebSocket during the sampled 300 ms of reply playback. These are reproducible failure paths. The app does not retain caller audio, so the original two one-word turns cannot be replayed to distinguish their individual triggers.

## Changes and verification

- End-of-turn detection now allows 1.3 seconds of silence, requires at least 200 ms of detected speech and rejects audio cut off at the length limit. Capture format and device rate are reported separately at call startup.
- The browser mutes its microphone and discards stale worklet packets during reply playback. The server drops microphone frames during the same interval. After playback or **Interrupt reply**, the browser waits 300 ms before reopening the mic.
- The recognizer reports confidence where available. The session requests a repeat for low-confidence speech or a single word that covers a substantially longer utterance. Draft text may change and never reaches the agent. The final transcript is shown separately.
- Docker defaults to offline Faster-Whisper `base.en` with CPU INT8 inference and four threads. Vosk remains selectable. Both recognizers load their configured local models before accepting calls.

## Before and after

The corpus consists of seven phrases synthesized with the installed Microsoft Heera and Ravi Indian English voices. The same 14 clean clips were used across runs. Eight additional clips contain an inserted one-second pause. Word error rate is calculated as insertions, substitutions, and deletions divided by reference words. Case, punctuation and the written forms `two` and `2` are normalized for scoring. Paused word error for the old detector is calculated over the concatenated fragments, which were separate turns in the app.

| Configuration | Clean word error | Exact clean clips | Paused clips captured in one turn | Paused word error |
| --- | ---: | ---: | ---: | ---: |
| Prior detector and small Indian English Vosk | 10.5% (8/76) | 9/14 | 0/8 | 17.3% (9/52) |
| Updated detector and the same Vosk model | 10.5% (8/76) | 9/14 | 8/8 | 17.3% (9/52) |
| Updated detector and Faster-Whisper `base.en` | 2.6% (2/76) | 13/14 | 8/8 | 5.8% (3/52) |

The timed comparison ran each updated recognizer in its own Windows Python process. Decode timings cover inference on captured audio and exclude the endpoint wait, agent and playback. Peak resident set size includes the Python process and locally loaded dependencies.

| Updated configuration | Model load | Median clean decode | Maximum clean decode | Peak process memory |
| --- | ---: | ---: | ---: | ---: |
| Small Indian English Vosk | 0.51 s | 1.57 s | 1.83 s | 174 MiB |
| Faster-Whisper `base.en` | 4.10 s | 1.24 s | 2.17 s | 357 MiB |

All 14 clean Faster-Whisper clips passed the confidence gate. One paused clip was decoded correctly and prompted for a repeat because one word had low confidence. That retry is separate from raw recognizer accuracy.

### Typed and spoken results

The typed phrases were submitted to the text API. The corresponding audio clips were streamed as PCM to the Docker WebSocket. Each test used a new conversation. Intent and reply matched the typed case for 13 of 14 voice turns.

| Phrase | Typed intent | Heera and Ravi voice results |
| --- | --- | --- |
| Hello, how are you? | Out of domain | Both exact. Same existing greeting limitation as typed input. |
| What is the rent at Cedar Court? | Live pricing | Both exact and returned the same live rents. |
| Are there any two-bedroom apartments available? | Live availability | Both exact after punctuation normalization. The agent asks which property to check. |
| Can I schedule a property viewing? | Schedule a viewing | Both exact and asked for the missing booking details. |
| Is parking available? | Search knowledge | Both exact and routed to the knowledge tool. |
| Are pets allowed in this apartment? | Search knowledge | Ravi was exact. Heera decoded “Arpets” and reached the out-of-domain route. |
| Thank you for your assistance. | Out of domain | Both exact. Same existing courtesy limitation as typed input. |

## Reproduce the checks

With the repository virtual environment active and a local model available, run the synthetic benchmark and the opt-in real recognition regression. The benchmark requires `psutil` for process memory sampling. The [fixture archive](../backend/tests/data/indian_english_stt.zip) contains synthetic 16 kHz mono PCM WAV files and expected phrases. The app never reads those expected phrases at runtime.

```powershell
python -m pip install -r backend/requirements-voice-whisper.txt
python -m pip install psutil
python -m backend.tests.voice_benchmark faster_whisper .model-cache/faster-whisper-base.en
$env:VOICE_TEST_WHISPER_MODEL = (Resolve-Path .model-cache/faster-whisper-base.en).Path
python -m pytest backend/tests/test_voice_accuracy.py -q
```

For manual testing, open the voice console on the port published by Docker and grant microphone access. Read the seven phrases in the table, leaving a short pause between phrases. Repeat the pricing question with a one-second pause after “rent.” The draft can change while listening, and the final transcript should appear once. Let a reply play without speaking and check that no new user turn appears. Use **Interrupt reply** if you want to speak before playback finishes. Compare any questionable transcript with the same question sent through the [typed conversation API](../README.md#text-agent).

Read structured server diagnostics with `docker compose logs api`. Look for `voice_capture_format`, `voice_recognizer_ready` and `voice_recognition`. Logs include provider, model, format, duration, word count, confidence and the accept or retry decision. Raw microphone audio is never logged. Text logging defaults to off. For a synthetic debugging call, `VOICE_LOG_TRANSCRIPT_TEXT=true` adds recognized and submitted text, with contact and credential patterns redacted. Leave it off for real caller traffic, since pattern redaction cannot identify every private phrase.

## Remaining limitations

The benchmark uses two synthetic voices. Accuracy and echo behavior still need to be checked with the caller's physical microphone, room and accent. High-confidence substitutions remain possible, and pauses longer than 1.3 seconds can end a turn. The current playback policy requires pressing **Interrupt reply** to speak over a reply.
