# Build state

## Local speech accuracy update · December 14, 2026

- Reproduced recognition substitutions with complete audio, premature endpointing on one-second pauses, and microphone streaming during reply playback. Edge used a 48 kHz microphone track and correctly emitted 16 kHz mono PCM16. The original “top” and “joke” were processed as finalized turns.
- Docker now defaults to Faster-Whisper `base.en` on CPU. Vosk remains selectable. The call displays drafts separately, validates final confidence, waits 1.3 seconds before ending an utterance, and holds the microphone during reply playback and the echo delay.
- On 14 clean synthetic Indian English clips, word error fell from 10.5% to 2.6%. Exact transcripts and typed-versus-voice intent and reply agreement were 13/14. All eight paused fixtures stayed in one turn. The [investigation and manual procedure](docs/voice-accuracy.md) record the measurements and remaining errors.
- All 101 backend tests passed with actual local recognition enabled. The production frontend built and all three Playwright tests passed against Docker, including the microphone mute and no-frames-during-playback assertions. Hosted CI verification is pending publication.

## Voice, routing, and retrieval update · December 13, 2026

- Reproduced the fixed Cedar Court transcript with two different input WAVs. Both returned the same sentence at the mock transcriber, before intent classification. Docker Compose now builds and loads the offline Indian English model by default. Mock mode requires an explicit setting, and model initialization failures disable calls with a reason while the API remains available.
- Vosk draft transcripts appear separately from finalized turns. Only finalized speech goes to the agent. The detector allows an 800 ms pause and discards audio cut short by browser backpressure. The running demo uses Microsoft Heera for replies in Edge.
- Local routing combines explicit rules with embedded intent examples. It supports property details and comparisons, follow-ups, live inventory, and conversation-scoped viewing cancellations with a separate confirmation. Gemini continues to use the structured route contract.
- Migration `0006_knowledge_text_search` adds the full-text GIN index for existing and future chunks. Retrieval combines lexical and vector candidates, normalizes common paraphrases, and reranks verbatim excerpts. The evaluation found relevant evidence at rank 1 for 12/12 supported questions, answered all four paraphrases correctly, and declined 7/7 unsupported questions. All 12 answers had verifiable citations.
- Locally verified 97 backend tests, three Playwright tests using a synthetic Indian English microphone fixture, the frontend production build, and the migration schema. Two additional real Vosk browser checks produced distinct cited answers for deposits and pets and confirmed `en-IN` playback. GitHub Actions now uses `ubuntu-24.04` for the pinned Playwright version. The hosted result for this update is pending publication.

## Module 5 · Dashboard, evaluation, and deployment

Completed on December 8, 2026.

- The React dashboard manages knowledge files, properties, unit availability, viewing appointments, and support tickets. It shows conversation transcripts, summaries, and tool execution records, along with retrieval outcomes and voice latency percentiles.
- The admin API uses server-side sessions with expiring cookies, a mutation header, and login and request limits. The public voice console requires consent and can be disabled by configuration. Administrators can delete conversation records individually or run the 30-day retention purge. Bookings remain available after the related transcript is deleted.
- Docker Compose builds and serves the API and dashboard behind Nginx, applies database migrations before startup, and offers a secret-file overlay for HTTPS deployment. GitHub Actions is configured to test the backend, migration schema, frontend build, and browser flows.
- [README.md](README.md) contains the architecture, database design, API and deployment instructions, screenshots, and evaluation results. The [27-second recorded demo](docs/media/demo.webm) shows real offline speech recognition, a cited deposit answer, and a live rent lookup against the seeded database. The screen recording has captions and no audio track.

### Verification commands

| Command or check | Observed result |
| --- | --- |
| `python -m pip check` | No broken requirements. |
| `python -m alembic upgrade head` and `python -m alembic check` | Applied `0005_dashboard` to the existing verification database. Alembic found no pending model changes. |
| `python -m pytest -p no:cacheprovider -q` | **92 passed in 68.47 seconds**, covering authentication, data retention, knowledge retrieval, tool routing, bookings, and the voice transport. |
| `npm.cmd run build` and `docker compose up --build -d --wait` | The frontend production build succeeded. The API and database reported healthy after migration, and Nginx served the dashboard. |
| `npm.cmd run test:e2e` | **3 passed** against the packaged stack. The scenarios covered administrator operations, a voice turn with reconnect, and microphone denial. |
| `docker compose -f compose.yaml -f compose.secrets.yaml config --quiet` | Validated the HTTPS secrets overlay configuration. |
| `node.exe frontend/scripts/record-demo.mjs` | Captured the screenshots and demo. Headless Edge loaded the 1280 × 800 video and reported a duration of 27.04 seconds. |

The labeled evaluation found the correct evidence at rank 1 and in the top 5 for **8/8** supported questions. Grounded answers and citations each passed **8/8** checks, and **6/6** unsupported questions were declined. Tool selection matched **6/6** scenarios, and **3/3** confirmed viewings were created and retrieved. Failure recovery passed the appointment lookup, knowledge tool timeout and invalid output, and speech provider checks. The two offline demo turns took **3,607.83 ms** and **1,718.36 ms** on the server.

### Known limitations

- Verification used a single local Compose instance, seeded data, and synthetic microphone input for browser automation. The live Gemini, Deepgram, and ElevenLabs accounts and an external HTTPS deployment remain to be verified.
- The retrieval fixture covers a small English corpus. The README includes the demo and the measured evaluation for the portfolio review.

The recommended Module 5 commit message is `feat: ship admin dashboard and deployment`.

### GitHub Actions follow-up

On December 9, 2026, the first hosted run reported 86 passing and six failing backend tests. The mock browser synthesizer setting was shared with the Python tests, changing the consent profile expected by their WebSocket fixture. The workflow now sets mock synthesis inside the browser step, and the Python fixture sets its own profile. [First GitHub Actions run](https://github.com/subrahmanyam-padala/AI-Calling-Agent-with-RAG/actions/runs/48008783314)

All 92 backend tests passed locally in 34.53 seconds with the original `VOICE_TTS_PROVIDER=mock` override still enabled. Alembic found no pending schema changes. The three Playwright tests passed against the packaged stack with mock synthesis in 16.5 seconds. The hosted run for the correction is pending publication.

### Indian English voice verification

On December 13, 2026, the local Docker demo switched to real Vosk recognition with the Indian English model and device-local speech with `VOICE_TTS_LANGUAGE=en-IN`. Edge transcribed two synthetic questions about deposits and pets, displayed separate cited answers, and started playback using Microsoft Heera. The frontend production build and all 92 backend tests passed. The [README](README.md#real-speech-without-provider-credentials) has the Docker setup.

## Module 4 · Browser voice agent

Completed on December 8, 2026.

- The React and TypeScript console streams microphone audio through an AudioWorklet and WebSocket. It shows live transcripts, citations, call status, viewing confirmation, summaries, and timing. Start, pause, resume, and end controls manage capture and playback.
- The server detects utterance boundaries and forwards transcripts to the same LangGraph agent used for text. A new voice onset interrupts playback. Explicit confirmation remains bound to the displayed viewing proposal.
- The browser asks for consent before opening its microphone. PostgreSQL stores the consent version, provider profile, transcript, and a hash of the reconnect token. Raw audio stays in memory. An interrupted connection can restore recent messages and the active viewing proposal.
- Speech adapters cover mock mode, offline Vosk transcription, optional Deepgram transcription, device-local browser speech, and optional ElevenLabs speech clips. The mock tone and local browser speech both exercise actual playback controls.

### Verification commands

| Command or check | Observed result |
| --- | --- |
| `docker compose --env-file .env.module2-verification -p calling-agent-module2-verify up -d --wait db` | Started the isolated PostgreSQL 18.7 and pgvector 0.8.7 verification database. |
| `python -m pip install -r backend/requirements-voice-local.txt`, `python -m pip check`, and `npm.cmd install` | Installed Vosk and the React, TypeScript, Vite, and Playwright dependencies. The frontend dependency tree is recorded in the npm lockfile. |
| `python -m alembic upgrade head` and `python -m alembic check` | Applied `0004_browser_voice`. Alembic found no pending model changes. |
| `python -m pytest -p no:cacheprovider -q` | **85 passed in 63.57 seconds**. The eight Module 4 tests exercise consent, PCM turn detection, playback interruption, booking confirmation, reconnect, provider failures, and transport contracts. |
| `npm.cmd run build` | TypeScript checking and the Vite production build succeeded. |
| `npm.cmd run test:e2e` | Two tests passed with both speech providers mocked. Two passed with real Vosk recognition and a test audio clip. Two passed with Vosk and real device-local speech in headless Edge. The browser used a synthetic spoken microphone fixture for the Vosk runs. |

### Observed timing samples

These are individual local smoke-test turns. Neither mock timing nor cold model loading is a throughput or production benchmark.

| Mode | Transcription | Agent | Server synthesis | Server total | Browser playback startup |
| --- | ---: | ---: | ---: | ---: | ---: |
| Mock recognition and test tone | 0.13 ms | 219.84 ms | 0.08 ms | 224.51 ms | 124 ms |
| Cold Vosk and device-local speech | 2,821.39 ms | 121.35 ms | Device-side | 2,944.64 ms | 323 ms |

The server total begins at the detected utterance boundary and excludes the roughly 600 ms silence used to detect it. Vosk loaded its model during the first transcription. Device-local speech generation is reflected in browser playback startup. In a slower cold run, the short microphone fixture looped during transcription and interrupted the pending reply. The offline verification fixture was padded with additional silence for playback testing.

### Known limitations and next module

- Deepgram and ElevenLabs request/response paths were tested using a mocked HTTP transport. Live provider verification remains pending.
- The energy-based turn detector can be triggered by background noise. Browser resume state stays in the current tab. The active connection guard assumes a single local API process.
- Module 5 adds management, access controls, retention, deployment, and portfolio evaluation.

The recommended Module 4 commit message is `feat: add browser voice calling and speech providers`.

## Module 3 · Stateful text agent and tool calling

Completed on December 7, 2026.

- A bounded LangGraph workflow classifies each text turn, validates tool arguments, and runs up to one tool. The local router works without a provider key. Optional Gemini routing uses structured output and falls back to local routing when the provider fails or conflicts with explicit live-data intent.
- Seven tools cover knowledge search, property search, live availability, live pricing, viewing creation, appointment lookup, and human escalation. Business replies use stored results. The knowledge tool preserves source citations from Module 2.
- PostgreSQL stores conversation state, drafts, transcripts, outcomes, and idempotent turn receipts. A viewing requires an explicit confirmation and the current proposal UUID. A proposal expires after ten minutes. Booking and receipt writes commit together. Appointment lookup is scoped to the conversation that created the booking.
- The text API can start and end conversations, accept turns, retrieve ordered messages and tool outcomes, and return summaries and queued support tickets. Tool activity includes elapsed time and error codes when applicable.

### Verification commands

| Command or check | Observed result |
| --- | --- |
| `docker compose --env-file .env.module2-verification -p calling-agent-module2-verify up -d --wait db` | Reused the isolated PostgreSQL 18.7 and pgvector 0.8.7 verification database. |
| `python -m pip install -r backend/requirements-dev.txt` and `python -m pip check` | Installed LangGraph 1.2.25 alongside the existing dependencies. Pip found no broken requirements. |
| `python -m alembic current`, `python -m alembic upgrade head`, and `python -m alembic check` | Upgraded the seeded Module 2 database from `0002_knowledge_chunks` to `0003_conversation_agent`. Alembic reported no pending model changes. |
| `python -m pytest -p no:cacheprovider -q` | **77 passed in 69.20 seconds**. The 27 new cases cover routing, grounded tool selection, persistent memory, confirmation, expiration, concurrent retries, atomic rollback, conflicts, transcript ordering, escalation, and failure recovery. |
| `python -m uvicorn backend.app.main:create_app --factory --host 127.0.0.1 --port 58135 --no-access-log` | Live HTTP smoke test verified readiness, INR 36,500.00 rent for A-302, a cited `pricing-rules.md` answer, a confirmed viewing, an identical receipt on retry, four recorded turns, and the closing summary. |

### Known limitations and next module

- The local router handles common English requests. Viewing times use ISO 8601 with a UTC offset or typed fields. The API currently runs locally with fictional data. Authentication and data retention are scheduled for Module 5.
- The Gemini routing path was exercised with substitute provider responses, including a provider failure and contradictory intent. Live Gemini routing remains pending.
- Escalation creates a durable support ticket linked to the conversation. Operator notifications and the support console are future integrations.

The recommended Module 3 commit message is `feat: add stateful real estate text agent`.

## Module 2 · RAG Knowledge Engine

Completed on December 7, 2026.

- Multipart ingestion supports PDF, UTF-8 TXT, and Markdown. LangChain chunking preserves PDF page boundaries and stores each chunk's identity, source, text, and local BGE embedding in pgvector.
- SHA-256 content hashes and a transaction keep uploads idempotent, including concurrent duplicates. Existing metadata without chunks can be indexed on re-upload.
- The retrieval endpoint ranks chunks by exact cosine similarity. The answer endpoint checks source evidence, assembles verbatim excerpts, and emits citations or an insufficient-evidence fallback. Gemini is an optional structured selector. Local selection is the default.
- The four fictional knowledge files cover policies, amenities, pricing rules, and viewing FAQs. They produced eight indexed chunks with the default settings.

### Evaluation results

The [14-question fixture](backend/tests/data/knowledge_eval.json) ran through the FastAPI endpoints using the real local BGE model and PostgreSQL 18.7 with pgvector 0.8.7. A retrieval hit requires a chunk from the expected file containing the labeled facts. Answer correctness uses expected source and phrase checks. Citation fidelity verifies the filename, document ID, page, chunk ID, and verbatim excerpt against the retrieved data.

| Metric | Initial evidence check | Final evidence check |
| --- | ---: | ---: |
| Relevant chunk at rank 1 | 8/8 | 8/8 |
| Relevant chunk in top 5 | 8/8 | 8/8 |
| Correct supported answers | 8/8 | 8/8 |
| Abstention on unsupported questions | 3/6 | 6/6 |
| Answered responses with verifiable verbatim citations | 11/11 | 8/8 |

The three initial false answers concerned a swimming pool, a gym membership fee, and a legal renewal cap. The passages were authentic but did not answer the questions. Requiring stronger question-term coverage in the actual excerpt resolved all three on the same dataset. This is a small tuning and regression fixture. Exact semantic retrieval reached the maximum measured top-1 result here, so Module 2 kept exact retrieval with no additional keyword ranker.

### Verification commands

| Command or check | Observed result |
| --- | --- |
| `docker desktop start --detach`, `docker compose up -d --wait db`, and `docker compose config --quiet` | Started the Linux engine, pulled the pinned pgvector image, and validated the Compose configuration. Used an isolated Compose project on port `55434`. |
| `python -m pip install -r backend/requirements-dev.txt` and `python -m pip check` | The direct pins installed on Python 3.13. No broken requirements were reported. |
| `python -m alembic upgrade head`, `python -m alembic current`, and `python -m alembic check` | Applied `0002_knowledge_chunks`, confirmed head, and found no pending model changes. |
| `python -m backend.app.db.seed` and `python -m backend.app.knowledge.seed` | Seeded the business catalog and four knowledge documents. A second knowledge seed reported all four already indexed. |
| `python -m pytest -p no:cacheprovider -q` | **50 passed in 20.08 seconds**. Includes Module 1 regression tests and 18 Module 2 cases covering extraction, chunking, duplicate uploads, PDF citations, fallback, injection resistance, provider behavior, and evaluation. |
| `python -m pytest -p no:cacheprovider -q -rP backend/tests/test_knowledge.py::test_knowledge_evaluation` | **1 passed in 1.69 seconds**. Reproduced the final counts above. |
| `python -m uvicorn backend.app.main:create_app --factory --host 127.0.0.1 --port 58134 --no-access-log` | Live HTTP smoke test confirmed readiness, Swagger HTTP 200, a cited security deposit answer, and repeated multipart upload HTTP 200. |

### Known limitations and next module

- Gemini's request and structured response were tested with a mocked HTTP transport. The live Gemini account path was not exercised. The measured evaluation used local generation with real embeddings.
- Scanned PDFs without a text layer require OCR before upload. The English embedding model and conservative evidence check may abstain on heavily paraphrased questions. Source excerpts verify provenance and can reflect mistakes in the uploaded document.
- The knowledge API is intended for local demo use. Access controls and document management are scheduled for Module 5.

The recommended Module 2 commit message is `feat: add grounded real estate knowledge engine`.

## Module 1 · Backend foundation and business APIs

Completed on December 7, 2026.

- FastAPI modular backend with environment configuration, Pydantic validation, JSON request logs, correlated error responses, liveness, and database readiness.
- SQLAlchemy models and Alembic revision `0001_business_foundation` for properties, units, availability, customers, appointments, conversations, messages, and knowledge documents.
- Property search, details, pricing and amenities, current inventory, viewing creation, and appointment lookup. A repeatable seed provisions three fictional properties and seven units across Hyderabad and Bengaluru.
- Viewing requests require timezone-aware times and a duration of 15–120 minutes. A unit must be available by the start time. Confirmed bookings exclude overlapping viewings per unit and customer. Duplicate or conflicting requests receive HTTP 409 and leave no partial customer insert.
- Windows PowerShell setup, Docker Compose for a local development database, and an architecture and API guide in [README.md](README.md).

## Verification

| Command or check | Observed result |
| --- | --- |
| `py -3.13 -m venv .venv` and pip bootstrap | The sandbox blocked temporary files on the first attempt. Pip bootstrap completed outside the sandbox. |
| `python -m pip install -r backend/requirements-dev.txt` and `python -m pip check` | The final dependency set installed and pip found no broken requirements. |
| `python -m alembic upgrade head`, `python -m alembic current`, and `python -m alembic check` | Applied revision `0001_business_foundation`. Alembic reported the revision at head and no new upgrade operations. |
| `python -m backend.app.db.seed` | Seed command succeeded. The integration suite checked counts after repeated seeds. |
| `python -m pytest -p no:cacheprovider -q` | **32 passed in 7.50 seconds** against native PostgreSQL 18.7 with Python 3.13. Tests covered availability, validation, database constraints, concurrent requests, transaction rollback, and unavailable-database behavior. |
| `python -m uvicorn backend.app.main:create_app --factory --host 127.0.0.1 --port 58133 --no-access-log` | A live HTTP smoke test verified database readiness, Swagger HTTP 200, and two Hyderabad catalog matches. |
| `docker compose config --quiet` | Compose configuration validated. The Docker Desktop Linux engine was unavailable, so runtime verification used a separate native PostgreSQL instance. |

The first API test exposed a UTC offset difference between the response from creating an appointment and the response from reading it back. PostgreSQL connections now use UTC, and the final suite verified that both responses agree.

## Module 1 design boundaries

- Module 4 adds WebSocket voice and measures latency. Module 5 adds management, access controls, data retention, deployment, and end-to-end evaluation.
- The Module 1 API is intended for loopback use with fictional data. It exposes viewing creation and lookup without authentication. Viewing cancellation and business hours are outside the current API.
- The booking model assumes each unit and each customer can have one confirmed viewing at a time. Availability is one current record per unit.

The recommended commit message is `feat: build real estate business API foundation`.
