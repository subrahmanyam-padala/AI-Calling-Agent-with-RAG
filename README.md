# AI Calling Agent with RAG

Real-estate teams answer the same policy questions repeatedly while keeping rent, inventory, and viewing availability current. This application answers those questions in a browser call and checks the live catalog before presenting prices or booking a viewing. A management dashboard gives staff access to the documents, inventory, appointments, call transcripts, and outcomes behind each answer.

[Watch the recorded demo](docs/media/demo.webm) · [Set up locally](#local-setup-with-powershell-and-docker-desktop) · [Test your microphone](#manual-voice-check) · [Release validation](docs/PROJECT_TEST_REPORT.md#13-release-validation)

The screen recording uses two synthetic microphone questions, real offline Vosk recognition, device-local speech, pgvector retrieval, and the live pricing tool. The recording is silent, with the actual questions, replies, and citations shown in the browser transcript.

| Voice console | Administrator dashboard |
| --- | --- |
| ![Browser call displaying cited policy and live pricing replies](docs/media/voice-console.png) | ![Administrator dashboard showing outcomes and latency measured from local test calls](docs/media/dashboard.png) |

## Features

- Browser calls with microphone consent, interruption, pause, reconnect, transcripts, and summaries.
- Cited answers from PDF, TXT, and Markdown, with an insufficient-evidence response when the indexed material cannot answer the question.
- Live rent and inventory checks, explicit viewing confirmation, transaction-safe booking, and a human support queue.
- Administrator access to document and catalog management, appointment cancellation, transcript cleanup, and measured tool outcomes and voice latency.

## Architecture

```mermaid
flowchart LR
    UI[React voice console and administrator dashboard] -->|REST via Nginx| API[FastAPI modular monolith]
    UI <-->|WebSocket audio and transcripts| Voice[Voice session and turn detection]
    Voice <--> Speech[STT and TTS interfaces]
    Voice --> Agent[LangGraph conversation workflow]
    API --> Agent
    API --> Business[Property and appointment services]
    API --> Knowledge[LangChain document processing and retrieval]
    Agent --> Business
    Agent --> Knowledge
    Agent <--> LLM[LLM interface and Gemini adapter]
    Knowledge <--> LLM
    Business <--> DB[(PostgreSQL and pgvector)]
    Knowledge <--> DB
    Agent <--> DB
    API --> Admin[Administrator access, management, and retention]
    Admin <--> DB
```

FastAPI runs the business services, knowledge engine, and text agent in one backend process. Live inventory and appointment results come from PostgreSQL. The knowledge engine provides cited evidence for policies and FAQs. The agent routes each request to the appropriate source and checks customer confirmation before it creates an appointment.

The browser streams microphone frames to a voice session. The session detects utterance boundaries, transcribes completed utterances, and forwards the text to the agent. Replies are spoken in the browser or played from a server-generated clip. Select **Interrupt reply** to stop playback. The browser mutes the microphone during speech and waits 300 ms before resuming capture.

Docker uses local Faster-Whisper `base.en` for final speech and `small.en` for selected uncertain utterances. Two final workers serve independent calls. Short questions skip preview inference. The knowledge service searches PostgreSQL for every question and reuses up to 128 document excerpt vectors for ranking. Local answers use cited excerpts. When configured, Gemini routing and evidence selection share an API client for the app lifetime. Tool authorization stays in the backend.

## Layout

```text
backend/
  app/
    main.py          FastAPI factory and health checks
    core/            Settings, structured logging, and error responses
    db/              SQLAlchemy models, sessions, and the catalog seed
    properties/      Search, details, and current availability
    appointments/    Viewing creation and lookup
    knowledge/       Document ingestion, embeddings, retrieval, and answers
    agent/           Text routing, tools, confirmation, and conversation history
    voice/           WebSocket lifecycle, consent, turn detection, and speech adapters
    admin/           Management APIs, analytics, and retention
  knowledge_samples/ Fictional policies, amenities, pricing rules, and FAQs
  migrations/        Alembic environment and versioned schema
  tests/             API and PostgreSQL integration tests
  requirements*.txt  Runtime and test dependencies
compose.yaml         Database, migrations, API, and web container
frontend/            React consoles, AudioWorklet, and Playwright tests
docs/media/          Recorded end-to-end demo and screenshots
```

The React and TypeScript console uses Vite for local development and builds.

## Database design

| Table | Relationships and invariants |
| --- | --- |
| `properties` | Unique slug, location, description, and amenities. |
| `property_units` | Property foreign key and unique unit number within a property. Rent uses a fixed-precision decimal and a currency code. |
| `availability` | At most one current row per unit. `available_from` is required for `available` and absent for the other states. A missing row means availability is unknown. |
| `customers` | Unique normalized email. Booking gets or creates this row inside the appointment transaction. |
| `appointments` | Unit and customer foreign keys, plus an optional conversation reference for agent bookings. Two GiST exclusion constraints protect each confirmed time range, one per unit and one per customer. |
| `conversations` | Optional customer reference, channel, timestamps, summary, and active agent state. |
| `messages` | Conversation reference, optional turn reference, role, content, and timestamp. Deleting the conversation deletes its messages. |
| `agent_turns` | Sequence number and unique request ID per conversation, payload hash, routing result, tool details, and the exact response saved for retries. |
| `support_escalations` | One durable handoff ticket per conversation. |
| `knowledge_documents` | File name, media type, and unique SHA-256 content hash. |
| `knowledge_chunks` | Document foreign key, per-document ordinal, nullable PDF page, normalized text, and a 384-dimensional pgvector embedding. |
| `voice_sessions` | Conversation reference, consent version and timestamp, provider configuration, and hashed reconnect credential. |
| `voice_timings` | One measured telemetry row per call turn, removed with the conversation. |
| `admin_sessions` | Hashed opaque session credentials and expiration. |

Appointments use timezone-aware timestamps and half-open intervals, so a viewing can start at the instant another ends. The database protects against concurrent overlap even when requests reach separate backend processes. The transaction also locks the unit and availability rows while it verifies that the unit is available by the requested viewing start. If a booking conflicts, the transaction rolls back any new customer it created. [PostgreSQL range constraints](https://www.postgresql.org/docs/18/rangetypes.html#RANGETYPES-CONSTRAINT) · [SQLAlchemy PostgreSQL dialect](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html)

## Local setup with PowerShell and Docker Desktop

Run these commands from the repository root with Docker Desktop's Linux engine running. Generate `.env` once for a fresh database volume. Keep that file for subsequent starts because PostgreSQL sets the password when the volume is initialized. If you already have `.env`, keep its database settings and add a generated `ADMIN_PASSWORD` of at least 16 characters. [Docker Desktop for Windows](https://docs.docker.com/desktop/setup/install/windows-install/) · [Compose startup order](https://docs.docker.com/compose/how-tos/startup-order/)

```powershell
$moduleDbPassword = [guid]::NewGuid().ToString('N')
$moduleAdminPassword = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
@"
POSTGRES_DB=calling_agent
POSTGRES_USER=calling_agent
POSTGRES_PORT=55432
POSTGRES_PASSWORD=$moduleDbPassword
DATABASE_URL=postgresql+psycopg://calling_agent:${moduleDbPassword}@127.0.0.1:55432/calling_agent
TEST_DATABASE_URL=postgresql+psycopg://calling_agent:${moduleDbPassword}@127.0.0.1:55432/calling_agent_test
ADMIN_PASSWORD=$moduleAdminPassword
LOG_LEVEL=INFO
VOICE_TTS_LANGUAGE=en-IN
"@ | Set-Content -Encoding ascii .env

docker compose up --build -d --wait
docker compose exec -T api python -m backend.app.db.seed
docker compose exec -T api python -m backend.app.knowledge.seed
Invoke-RestMethod http://127.0.0.1:8080/health/ready
Invoke-RestMethod http://127.0.0.1:8080/api/v1/voice/config
```

Open `http://127.0.0.1:8080` for calling and `http://127.0.0.1:8080/admin` for management. Sign in with the password from your local `.env`. Docker builds with local Faster-Whisper and Vosk models and uses Faster-Whisper by default. The first knowledge seed downloads the public BGE embedding model into the persistent model cache. An empty index returns immediately. On restart with indexed documents, the API warms the model before readiness. Check `/health/live` and `/health/ready` on the web port for JSON status. Stop the local stack with `docker compose stop`. [Speech accuracy results and manual checks](docs/voice-accuracy.md)

### Native development and tests

Use Python 3.13 and Node.js 22.12 or newer on the Node 22 line. Start only the database from Compose if you want to run the API and Vite directly.

```powershell
docker compose up -d --wait db
docker compose exec -T db createdb -U calling_agent calling_agent_test

py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m backend.app.db.seed
.\.venv\Scripts\python.exe -m backend.app.knowledge.seed
.\.venv\Scripts\python.exe -m pytest -q
$env:VOICE_STT_PROVIDER = 'faster_whisper'
$env:VOICE_WHISPER_MODEL = (Resolve-Path '.model-cache/faster-whisper-base.en').Path
$env:VOICE_WHISPER_REVIEW_MODEL = (Resolve-Path '.model-cache/faster-whisper-small.en').Path
$env:VOICE_TTS_LANGUAGE = 'en-IN'
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:create_app --factory --host 127.0.0.1 --port 8000 --ws-max-size 8192 --no-access-log
```

For native voice, install `backend/requirements-voice-whisper.txt` in the virtual environment and place the Faster-Whisper model files at the paths above before running the API. The review model is optional in native mode. The native default disables speech recognition. In another PowerShell window, check `(Invoke-RestMethod http://127.0.0.1:8000/api/v1/voice/config).enabled` before opening the console. The browser needs an installed local voice for the configured language.

If you already set up Module 1, reuse your `.env` and database volume. Rerun `docker compose up -d --wait db` to use the pgvector image, install the updated dependencies, apply the migration, and run the knowledge seed. Run `createdb` once per volume. Both seeds can be rerun. The first knowledge seed or query downloads the public BGE embedding model. The local answer path and tests can then run from the model cache without a paid API.

For an existing database, install the updated dependencies and run `alembic upgrade head`. The migrations preserve existing catalog, knowledge, and conversation records.

To open the browser console, keep the API running and use a second PowerShell window. Use Node.js 22.12 or newer on the Node 22 line.

```powershell
Set-Location frontend
npm.cmd ci
npm.cmd run dev
```

Open `http://127.0.0.1:5173`, accept the voice disclosure, and select **Start call**. Vite proxies REST and WebSocket requests to port 8000. Set `VOICE_API_TARGET` in the Vite process if your API uses another port. [Vite server proxy](https://vite.dev/config/server-options.html#server-proxy)

For a native PostgreSQL install, make pgvector available on the server and use separate application and test databases. The migration role needs permission to install `btree_gist` and `vector` in `public` unless those extensions are already installed there. The integration tests create and clean up their own schema inside the database ending in `_test`. [PostgreSQL `btree_gist`](https://www.postgresql.org/docs/18/btree-gist.html) · [pgvector installation](https://github.com/pgvector/pgvector#installation)

| Environment variable | Purpose |
| --- | --- |
| `DATABASE_URL` | Required for the API, seed, and Alembic. Use the `postgresql+psycopg` scheme. |
| `TEST_DATABASE_URL` | Required for integration tests. The database name must end in `_test`. |
| `LOG_LEVEL` | JSON request log level. Defaults to `INFO`. |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PORT` | Compose database name, role, and loopback host port. Defaults are `calling_agent`, `calling_agent`, and `55432`. |
| `POSTGRES_PASSWORD` | Required by Compose for a new local database volume. |
| `RAG_CHUNK_SIZE`, `RAG_CHUNK_OVERLAP` | Character limits for new documents, defaulting to 600 and 80. Duplicate uploads retain their existing chunks. |
| `RAG_MIN_SIMILARITY` | Minimum cosine similarity for answer evidence. Defaults to `0.64`. |
| `RAG_MODEL_CACHE` | Local embedding model directory. Defaults to `.model-cache`. |
| `RAG_ANSWER_PROVIDER` | `local` selects the highest-ranked eligible excerpt. `gemini` asks Gemini to select up to three eligible excerpts. |
| `AGENT_ROUTER` | `local` uses deterministic English routing. Set it to `gemini` to enable the Gemini intent classifier with local recovery. |
| `AGENT_KNOWLEDGE_TIMEOUT_SECONDS` | Maximum time the text turn waits for its knowledge tool. Defaults to `15` seconds. |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | API key required when either provider is configured for Gemini, and optional model override. Defaults to `gemini-3.1-flash-lite`. |
| `VOICE_STT_PROVIDER` | Docker Compose defaults to `faster_whisper`. A native API defaults to `disabled` until you select a provider. `vosk` is a lighter offline option. Set `mock` explicitly for automated tests or the labelled demo. `deepgram` sends each completed utterance to Deepgram. |
| `VOICE_TTS_PROVIDER` | `browser` uses a local device voice, `mock` plays a short test tone, and `elevenlabs` requests synthesized MP3. Defaults to `browser`. |
| `VOICE_TTS_LANGUAGE` | Optional locale for browser speech, such as `en-IN`. The browser uses an installed local voice for that locale. |
| `VOICE_ALLOWED_ORIGINS` | Comma-separated WebSocket origins. Defaults to the localhost and 127.0.0.1 Vite origins on port 5173. |
| `VOICE_VOSK_MODEL` | Path to a custom Vosk model. Docker ships the Indian English model under `/opt/vosk`. Native Vosk defaults to `.model-cache/vosk-model-small-en-us-0.15`. |
| `VOICE_WHISPER_MODEL` | Local Faster-Whisper model directory. Docker bundles `base.en` under `/opt/whisper`. Native Faster-Whisper defaults to `.model-cache/faster-whisper-base.en`. |
| `VOICE_WHISPER_REVIEW_MODEL` | Optional native path for a second local decode when an otherwise clear utterance has an uncertain word. Docker includes `small.en` for this check. It increases startup memory and adds latency on reviewed turns. |
| `VOICE_WHISPER_CPU_THREADS` | Number of threads for CPU inference. Defaults to 4. |
| `VOICE_MIN_CONFIDENCE` | Minimum aggregate provider confidence for a final transcript. Defaults to 0.68. |
| `VOICE_LOG_TRANSCRIPT_TEXT` | Defaults to `false`. Enable text diagnostics only for synthetic or consented debug calls. Standard diagnostics log recognition metadata and confidence. |
| `DEEPGRAM_LANGUAGE` | Transcription locale for Deepgram. Defaults to `en`. Nova-3 also supports `en-IN`. |
| `DEEPGRAM_API_KEY`, `DEEPGRAM_MODEL` | Deepgram API key and optional model override. Defaults to `nova-3`. |
| `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID`, `ELEVENLABS_MODEL` | ElevenLabs API key, voice ID, and optional model override. Defaults to `eleven_flash_v2_5`. |
| `ADMIN_PASSWORD`, `ADMIN_COOKIE_SECURE` | Administrator credential and optional HTTPS-only cookie flag. Use a generated password. Set the cookie flag to `true` behind HTTPS. |
| `CONVERSATION_RETENTION_DAYS` | Retention window for conversations. Defaults to `30`. |
| `PUBLIC_VOICE_ENABLED` | Enables the public browser voice endpoint. Defaults to `true`. |
| `WEB_PORT` | Loopback host port for the Compose web container. Defaults to `8080`. |

## API

When running the API directly, open Swagger at `http://127.0.0.1:8000/docs` or fetch `/openapi.json`. The public API exposes property and availability reads and the consented browser call. Management, text conversations, direct appointment operations, and knowledge operations require an administrator session. Send `X-Admin-Request: 1` for administrator writes, including login and logout.

| Method and path | Behavior |
| --- | --- |
| `GET /api/v1/properties` | Search by `q`, `city`, `bedrooms`, `currency`, `max_monthly_rent`, and `available_only`. Use `limit` and `offset` for pagination. Provide a currency with any rent ceiling. Unit filters must match the same unit. |
| `GET /api/v1/properties/{property_id}` | Get location, amenities, unit sizes, and monthly rents. Decimal prices are serialized as strings. |
| `GET /api/v1/properties/{property_id}/availability` | Return live unit status, `available_now`, and the recorded availability date when known. |
| `POST /api/v1/appointments` | Send `unit_id`, `customer` with `name` and `email`, and timezone-aware `starts_at` and `ends_at`. A viewing must start in the future and last 15–120 minutes. Success returns `201` and a `Location` header. An overlap or unavailable unit returns `409`. |
| `GET /api/v1/appointments/{appointment_id}` | Retrieve the appointment time, unit, and status by its UUID. |
| `POST /api/v1/knowledge/documents` | Upload `file` as multipart PDF, UTF-8 TXT, or UTF-8 Markdown (`.md`). A new document returns `201`. The same bytes return `200` with the existing document ID and `duplicate: true`. |
| `POST /api/v1/knowledge/retrieve` | Send `question` and optionally `top_k` (default `5`, maximum `20`). Returns hybrid-ranked chunks with cosine similarity, filename, PDF page, and chunk ID. |
| `POST /api/v1/knowledge/answer` | Send `question`. Returns an extractive answer and citations, or `insufficient_evidence` with an empty citation list. |
| `POST /api/v1/conversations` | Open a text conversation and get its UUID. |
| `POST /api/v1/conversations/{conversation_id}/turns` | Send `request_id` as a client-generated UUID and a `message`. Returns the selected intent, reply, and structured tool result when available. |
| `GET /api/v1/conversations/{conversation_id}` | Read the current summary, active confirmation proposal, and support ticket if present. |
| `GET /api/v1/conversations/{conversation_id}/messages` | Read the ordered transcript with `limit` and `offset`. |
| `GET /api/v1/conversations/{conversation_id}/actions` | Read ordered turn intents, tool outcomes, timings, and routing fallback flags with `limit` and `offset`. |
| `POST /api/v1/conversations/{conversation_id}/end` | Close the conversation and return its summary. Pending viewing details are cleared. |
| `GET /api/v1/voice/config` | Return the consent version, active providers, and external processing disclosures. |
| `WS /api/v1/voice/ws` | Start or resume a consented browser call, stream audio frames, and receive turn, playback, and latency events. |
| `GET /health/live` | Verify the HTTP process can respond. |
| `GET /health/ready` | Verify PostgreSQL and the business, knowledge, agent, and voice schemas are reachable. |
| `POST /api/v1/admin/login`, `POST /api/v1/admin/logout` | Open or revoke the cookie-backed administrator session. |
| `GET /api/v1/admin/analytics` | Return measured tool outcome counts and voice stage medians and p95 values for the chosen period. |
| `GET /api/v1/admin/documents`, `DELETE /api/v1/admin/documents/{id}` | List indexed files with chunk counts or delete a file and its chunks. |
| `POST /api/v1/admin/properties`, `PUT/DELETE /api/v1/admin/properties/{id}`, `POST /api/v1/admin/properties/{id}/units` | Create, edit, or delete a property and add its units. |
| `PUT/DELETE /api/v1/admin/units/{id}`, `PUT /api/v1/admin/units/{id}/availability` | Edit or remove a unit and update its live availability. |
| `GET /api/v1/admin/appointments`, `POST /api/v1/admin/appointments/{id}/cancel` | List and cancel viewings. |
| `GET /api/v1/admin/conversations`, `DELETE /api/v1/admin/conversations/{id}`, `POST /api/v1/admin/conversations/purge` | List, delete, or purge retained conversations. |
| `POST /api/v1/admin/escalations/{id}/resolve` | Mark a queued human support request as resolved. |

For PowerShell API requests, use the public web origin or the direct API URL and keep the cookie in a web request session. Enter the test administrator password locally into `$adminPassword` before this example.

```powershell
$apiUrl = 'http://127.0.0.1:8000/api/v1'
$adminHeaders = @{ 'X-Admin-Request' = '1' }
$loginBody = @{ password = $adminPassword } | ConvertTo-Json -Compress
Invoke-RestMethod "$apiUrl/admin/login" -Method Post -Headers $adminHeaders -ContentType 'application/json' -Body $loginBody -SessionVariable adminSession
```

## Knowledge engine

Upload limits are 5 MiB, 50 PDF pages, 200,000 normalized characters, and 500 chunks per document. PDF extraction preserves one-based page numbers and requires a text layer. TXT and Markdown citations use `null` for the page. LangChain splits each page independently. A unique content hash and a database transaction keep the document and its chunks consistent, including when identical uploads arrive concurrently.

Retrieval combines exact pgvector cosine search with indexed PostgreSQL full-text search. Common paraphrases such as “refundable rental bond” and “written rent estimate” are normalized before embedding and lexical search. The reranker checks useful query terms and compares the question to candidate sentences or adjacent sentences from the same paragraph. The server quotes only verbatim excerpts and fills citation metadata from PostgreSQL. If an excerpt mentions a property but lacks the requested fact, the answer can abstain. Chunks matching instruction-like patterns are excluded from answer candidates. Gemini mode sends eligible excerpts and the question to the provider, which returns excerpt IDs without tool access. [PostgreSQL text search](https://www.postgresql.org/docs/current/textsearch-controls.html)

```powershell
$ragBody = @{ question = 'How much is the standard security deposit?' } | ConvertTo-Json -Compress
Invoke-RestMethod "$apiUrl/knowledge/answer" -Method Post -Headers $adminHeaders -WebSession $adminSession -ContentType 'application/json' -Body $ragBody

.\.venv\Scripts\python.exe -m pytest -q -s backend/tests/test_knowledge.py::test_knowledge_evaluation
```

The evaluation uses 12 answerable questions, including four paraphrases, and seven unsupported questions against the four fictional sample documents. See the [evaluation dataset](backend/tests/data/knowledge_eval.json).

## Text agent

```mermaid
flowchart LR
    Input[Load and lock conversation] --> Route[Classify intent]
    Route --> Validate[Resolve references and check authorization]
    Validate -->|Tool authorized| Tool[Run one validated tool]
    Validate -->|Clarification or pending proposal| Reply[Build response]
    Tool --> Reply
    Reply --> Commit[Commit transcript, tool result, and conversation state]
```

Each turn starts a bounded LangGraph run from saved PostgreSQL state. It handles greetings, property details and comparisons, current rent and availability, policies and amenities, bookings and cancellations, and human handoff. Local routing combines explicit intent rules with embedded examples for ambiguous read-only requests. The optional Gemini router returns a structured intent. The server validates references and tool arguments and asks for missing details. Booking and cancellation require separate confirmation of a current proposal. Cancellation is scoped to the conversation that created the viewing. Relative spoken times such as “tomorrow at three PM” use India time. Include a UTC offset for a time in another zone.

Send a new `request_id` for each new message and reuse that ID and payload for retries. A replay returns the original receipt. Reusing the ID for different input returns HTTP `409`. A booking draft can be supplied over several turns, with an ISO 8601 start time including an offset and a name and email. If the customer supplies no end time, the draft proposes 30 minutes. To confirm, send a new turn with `message` set to `confirm` and `confirmation_id` set to the current proposal UUID. A proposal expires after 10 minutes, and a revised proposal gets a new UUID. The booking and the turn receipt commit together.

The local text router recognizes common English phrasing, catalog names, unit numbers, and optional structured fields such as `property_id`, `unit_id`, `appointment_id`, and `booking`. For precise booking input, `booking` accepts `unit_id`, `starts_at`, `ends_at`, `name`, and `email`. A human handoff is a durable queued ticket linked to the transcript. Notifications and a support operator interface belong to a later integration.

```powershell
$agentApi = "$apiUrl/conversations"
$agentConversation = Invoke-RestMethod $agentApi -Method Post -Headers $adminHeaders -WebSession $adminSession
$agentTurnUrl = "$agentApi/$($agentConversation.id)/turns"

$agentStart = [DateTimeOffset]::UtcNow.AddDays(2).ToString('yyyy-MM-ddTHH:mm:sszzz')
$agentDraft = @{
    request_id = [guid]::NewGuid()
    message = "Book a viewing for unit A-302 on $agentStart; name: Demo Viewer; email: viewer@example.com"
} | ConvertTo-Json -Compress
$agentProposal = Invoke-RestMethod $agentTurnUrl -Method Post -Headers $adminHeaders -WebSession $adminSession -ContentType 'application/json' -Body $agentDraft

$agentConsent = @{
    request_id = [guid]::NewGuid()
    message = 'confirm'
    confirmation_id = $agentProposal.pending_confirmation.id
} | ConvertTo-Json -Compress
Invoke-RestMethod $agentTurnUrl -Method Post -Headers $adminHeaders -WebSession $adminSession -ContentType 'application/json' -Body $agentConsent
```

## Browser voice

The microphone uses an AudioWorklet in a secure browser context such as localhost. Web Audio resamples the device stream to 16 kHz and the worklet emits 20 ms frames of mono, signed 16-bit little-endian PCM. The turn detector estimates quiet background noise, waits for 1.3 seconds of silence, and asks for a shorter or repeated question when audio is cut off. Draft results appear separately from the finalized transcript. Only a finalized transcript that passes confidence and completeness checks reaches the agent. Deepgram's current adapter transcribes completed utterances. [AudioWorklet](https://developer.mozilla.org/en-US/docs/Web/API/AudioWorklet) · [Vosk recognition API](https://github.com/alphacep/vosk-api/blob/master/python/vosk/transcriber/transcriber.py)

The first socket message is `start` with consent, provider profile, and capture format. The server replies with a session ID and a reconnect token. A reconnect restores up to 60 messages and the active proposal. Select **Confirm appointment** or **Confirm cancellation** to authorize the current proposal. During playback the browser mutes microphone capture, and the server ignores microphone frames until the browser acknowledges playback completion. Use **Interrupt reply** to stop playback and resume speaking after the short echo delay.

PostgreSQL stores consent, transcripts, replies, and summaries. The app keeps raw audio in memory while handling it. The console names any configured external processors before asking for consent. The reconnect token stays in the open tab's memory, so a full page reload starts a new call. The session guard is local to one API process.

### Real speech without provider credentials

The first Docker build downloads the pinned public models. Remove an older `VOICE_STT_PROVIDER=mock` or `VOICE_STT_PROVIDER=vosk` override to use Faster-Whisper by default. For Indian English replies, add the following to `.env` and run `docker compose up --build -d --wait`.

```dotenv
VOICE_TTS_PROVIDER=browser
VOICE_TTS_LANGUAGE=en-IN
```

Install an English (India) text-to-speech voice on your device if the browser asks for one. Windows offers Microsoft Heera and Ravi. To build a smaller Vosk-only image, set `VOICE_STT_PROVIDER=vosk` and `INSTALL_FASTER_WHISPER=false` before rebuilding. [Faster-Whisper](https://github.com/SYSTRAN/faster-whisper) · [Vosk models](https://alphacephei.com/vosk/models) · [Windows voices](https://support.microsoft.com/en-gb/accessibility/windows/narrator/appendix-a-supported-languages-and-voices)

#### Native development

For native Faster-Whisper, install `backend/requirements-voice-whisper.txt` and point `VOICE_WHISPER_MODEL` at the local model. Set `VOICE_STT_PROVIDER=faster_whisper` before starting Uvicorn. The commands below show the native Vosk alternative. [Vosk models](https://alphacephei.com/vosk/models)

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-voice-local.txt
New-Item -ItemType Directory -Path '.model-cache' -Force | Out-Null
Invoke-WebRequest 'https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip' -OutFile '.model-cache/vosk-model-small-en-us-0.15.zip'
Expand-Archive '.model-cache/vosk-model-small-en-us-0.15.zip' -DestinationPath '.model-cache'
$env:VOICE_STT_PROVIDER = 'vosk'
$env:VOICE_TTS_PROVIDER = 'browser'
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:create_app --factory --host 127.0.0.1 --port 8000 --ws-max-size 8192 --no-access-log
```

In **Mock microphone mode**, any detected utterance becomes “What is the rent at Cedar Court?” Use `VOICE_STT_PROVIDER=mock` explicitly to enable this mode. Use `VOICE_TTS_PROVIDER=mock` to test audio clips without an OS voice. Real speech-provider errors appear in the call UI. The API can continue serving text while an offline model fails its initialization check. For cloud adapters, supply the relevant keys through the API environment or `.env`. [Deepgram languages](https://developers.deepgram.com/docs/models-languages-overview) · [ElevenLabs text to speech](https://elevenlabs.io/docs/api-reference/text-to-speech/convert)

### Manual voice check

1. Set `VOICE_TTS_LANGUAGE=en-IN`, install a local English (India) voice and start the Docker stack. Check that the voice configuration shows an enabled recognizer, browser playback and `en-IN`.
2. Open `http://127.0.0.1:8080`, allow microphone access, accept the disclosure and select **Start call**. Ask “What is the rent at Cedar Court?” Compare the final transcript with your words. Listen for the property name, unit numbers and rupee amounts.
3. Ask “Is unit A-302 available?” and “Are pets allowed at Cedar Court?” Pause briefly mid-sentence and repeat once with normal room noise. Check that each request gets one relevant reply and that the policy answer cites a document.
4. Use speakers and check for an echo turn. Select **Interrupt reply**, wait for **Listening**, ask a follow-up and end the call. Record any transcription or pronunciation errors, the displayed latency and whether the summary matches the conversation.

### Voice tests and timing

Start the API with both voice providers set to `mock`, seed the isolated demo catalog, then run Vite or the Compose stack. From `frontend/`, run `npm.cmd run build` and `npm.cmd run test:e2e`. Set `VOICE_TEST_ADMIN_PASSWORD` in the test shell to the running test server's administrator password to enable the management test. Set `VOICE_UI_URL` to `http://127.0.0.1:8080` to test Compose. Set `VOICE_BROWSER_CHANNEL=msedge` to use installed Microsoft Edge, or install Chromium with `npm.cmd exec playwright install chromium`. [Playwright browser options](https://playwright.dev/docs/browsers)

For Vosk verification, set `VOICE_STT_PROVIDER=vosk` on the API, and set `VOICE_BROWSER_AUDIO` in the test shell to a 16 kHz mono PCM WAV saying “What is the rent at Cedar Court?” Use a short lead-in and at least 15 seconds of trailing silence so the loop leaves time for cold model loading. Use `VOICE_TTS_PROVIDER=browser` to verify a local device voice or `mock` to verify returned audio clips.

The console measures transcription, agent processing, server-side speech generation, and browser playback startup. The server total starts at the detected end of the utterance, so it excludes the silence used to detect the boundary and the time before audio starts playing. Browser synthesis reports playback startup on the client instead of a server synthesis time. See [BUILD_STATE.md](BUILD_STATE.md) for the measured smoke-test samples.

## Deployment and data access

The packaged stack uses a non-root Python image for the API, a Node build stage for the React app, Nginx for static files and WebSocket proxying, and PostgreSQL with pgvector. Only the web and database loopback ports are published. The migration container runs before the API starts, and the web container waits for API readiness. [Compose startup order](https://docs.docker.com/compose/how-tos/startup-order/) · [Nginx WebSocket proxying](https://nginx.org/en/docs/http/websocket.html)

For a single-server HTTPS deployment, place a TLS reverse proxy in front of the web loopback port and forward WebSocket upgrade requests. Set `VOICE_ALLOWED_ORIGINS` to the deployed HTTPS origin and set `ADMIN_COOKIE_SECURE=true`. Keep the API on the private Compose network and contain access to the database loopback port. Example secrets overlay setup with PowerShell:

```powershell
$deployDbSecret = [guid]::NewGuid().ToString('N')
$deployAdminSecret = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
New-Item -ItemType Directory -Path '.secrets' -Force | Out-Null
Set-Content -LiteralPath '.secrets/postgres_password' -Value $deployDbSecret -Encoding ascii -NoNewline
Set-Content -LiteralPath '.secrets/admin_password' -Value $deployAdminSecret -Encoding ascii -NoNewline
Set-Content -LiteralPath '.secrets/database_url' -Value "postgresql+psycopg://calling_agent:${deployDbSecret}@db:5432/calling_agent" -Encoding ascii -NoNewline
$env:VOICE_ALLOWED_ORIGINS = 'https://voice.example.com'
docker compose -f compose.yaml -f compose.secrets.yaml up --build -d --wait
```

Generate these files for a fresh database volume or use the existing database password and URL. The overlay mounts the database URL and administrator credential as files. The API also reads optional speech or Gemini secrets from files named after their settings in `/run/secrets`. For a local demo, use the base Compose file and a gitignored `.env`. The HTTPS-only cookie in the overlay requires a TLS reverse proxy. [Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/) · [Pydantic settings](https://pydantic.dev/docs/validation/latest/concepts/pydantic_settings/)

Administrator sessions expire after eight hours and are revoked on logout or password rotation. Cookies are HTTP-only and SameSite Strict. Authenticated mutations require the `X-Admin-Request` header. The single-process rate limiter caps login attempts per client, API requests per client, voice connections per client, and turns per voice session. When deploying behind multiple proxies, configure the trusted client-IP chain before relying on per-IP limits. The public voice endpoint can be disabled with `PUBLIC_VOICE_ENABLED=false`.

The API purges expired conversations at startup and hourly. It uses the closing time, latest agent turn, or start time, in that order. Administrators can delete an individual conversation or run the retention purge from the dashboard. Both delete transcripts, tool receipts, voice consent, timing events, and the related support ticket. They preserve booking and customer records referenced by the business workflow. Backup expiration is managed separately. To run retention manually with the API stopped and the database reachable, use `python -m backend.app.admin.retention`.

## Release evaluation

The following results come from the seeded PostgreSQL and pgvector test database using real local embeddings and local agent routing. The labeled cases are small regression fixtures, so these counts describe the tested scenarios.

| Measure | Observed result |
| --- | ---: |
| Relevant chunk at rank 1 and in top 5 | 12/12 at each cutoff |
| Correct supported answers and verifiable citations | 12/12 each |
| Unsupported questions correctly declined | 7/7 |
| Expected tool selected | 6/6 |
| Confirmed viewing created and found by the appointment tool | 3/3 |
| Failure recovery | 1/1 appointment lookup scenario, 2/2 timeout or invalid knowledge-tool cases, and 1/1 speech test covering transcription and synthesis failures |

The 31 December 2026 release validation passed **224 checks** with zero failures or skips. Five checks remain blocked. The results include 126 Python tests, seven browser tests, 52 live scenarios and 39 offline speech cases. All 16 clean stress questions were recognized exactly. Three simultaneous-call trials returned the rent turn in 1.33–1.53 s and the viewing turn in 1.32–1.53 s. A separate Edge call measured 2.96 s from the last voiced frame to playback. These timings reflect the local test host. [Release test report](docs/PROJECT_TEST_REPORT.md#13-release-validation)

Run the [evaluation fixture](backend/tests/test_release_evaluation.py) with `python -m pytest -q -s backend/tests/test_release_evaluation.py backend/tests/test_knowledge.py::test_knowledge_evaluation`. The [GitHub Actions workflow](.github/workflows/ci.yml) runs backend tests, validates migrations, builds the frontend, and runs the browser integration suite. See [BUILD_STATE.md](BUILD_STATE.md) for the executed local checks and results.

## Known limitations and future improvements

- The included knowledge set and routing fixtures cover a small English real-estate corpus. OCR, multilingual evaluation, and retrieval quality on larger corpora remain follow-up work.
- Browser speech requires an installed local voice. The synthetic microphone tests verified `en-IN` playback. Physical microphone input and human pronunciation checks remain open. Gemini, Deepgram and ElevenLabs require credentials for live validation.
- A second recognition pass adds latency. Noise may prompt a repeat, and a paused sample still produced a word substitution. The concurrent tests covered two callers on one API process.
- Administration uses one configured role. WebSocket ownership and rate limiting run in one process. A multi-instance deployment would need shared rate limits and session coordination. Individual staff accounts and broader audit and backup workflows are follow-up work.
- The human support workflow queues and resolves tickets inside the dashboard. Telephony and external support notifications are future integrations.

## Dependency rationale

The direct dependency pins are in `backend/requirements.txt` and `backend/requirements-dev.txt`. They were checked against maintainer documentation and installed together on Python 3.13 using PostgreSQL 18 with the pgvector extension.

| Dependency | Role |
| --- | --- |
| FastAPI and Uvicorn | ASGI routing, dependency injection, OpenAPI, and the HTTP server. [FastAPI version guidance](https://fastapi.tiangolo.com/deployment/versions/) · [Uvicorn](https://www.uvicorn.org/) |
| Pydantic, Pydantic Settings, and email-validator | Validate payloads, serialize responses, load environment settings, and validate contact email syntax. [Pydantic settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/) · [Pydantic email types](https://docs.pydantic.dev/latest/api/networks/#pydantic.networks.EmailStr) |
| SQLAlchemy and Psycopg | ORM mappings, transactions, PostgreSQL-specific SQL, and a binary PostgreSQL driver for Windows. [SQLAlchemy PostgreSQL dialect](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html) · [Psycopg installation](https://www.psycopg.org/psycopg3/docs/basic/install.html) |
| Alembic | Versioned schema changes, including PostgreSQL extensions and constraints. [Alembic](https://alembic.sqlalchemy.org/en/latest/front.html) |
| Pytest and HTTPX2 | Run PostgreSQL integration tests and drive the FastAPI test client. [FastAPI testing](https://fastapi.tiangolo.com/tutorial/testing/) · [HTTPX2](https://pydantic.dev/docs/httpx2/) |
| pypdf and python-multipart | Extract PDF text by page and accept file uploads. [pypdf text extraction](https://pypdf.readthedocs.io/en/latest/user/extract-text.html) · [FastAPI file uploads](https://fastapi.tiangolo.com/tutorial/request-files/) |
| LangChain Text Splitters | Split text recursively using paragraph, line, and character boundaries. [LangChain recursive splitter](https://docs.langchain.com/oss/python/integrations/splitters/recursive_text_splitter) |
| FastEmbed and BGE | Run a 384-dimensional English embedding model locally with ONNX. [FastEmbed](https://github.com/qdrant/fastembed) · [BGE model card](https://huggingface.co/BAAI/bge-small-en-v1.5) |
| pgvector extension and Python adapter | Store embeddings in PostgreSQL and query cosine distances through SQLAlchemy. [pgvector](https://github.com/pgvector/pgvector) · [pgvector Python](https://github.com/pgvector/pgvector-python) |
| Google Gen AI SDK | Call the optional Gemini selector with a typed JSON response schema. [Gemini structured outputs](https://ai.google.dev/gemini-api/docs/structured-output) |
| LangGraph | Run the bounded typed state graph with conditional routing. PostgreSQL owns the persisted conversation and booking state. [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api) |
| WebSockets and HTTPX2 | Serve live audio and control frames and call speech APIs over asynchronous HTTP. [FastAPI WebSockets](https://fastapi.tiangolo.com/advanced/websockets/) |
| React, TypeScript, Vite, and Playwright | Build, type-check, and exercise the browser voice console. [React release](https://react.dev/blog/2025/10/01/react-19-2) · [Vite](https://vite.dev/guide/) · [Playwright](https://playwright.dev/docs/intro) |
| Docker Compose and Nginx | Run the application and its migrations on one host and proxy API and WebSocket traffic. [Compose startup order](https://docs.docker.com/compose/how-tos/startup-order/) · [Nginx WebSocket proxy](https://nginx.org/en/docs/http/websocket.html) |

## Implementation history

1. **Backend foundation.** Verify migrations, seed data, business APIs, and concurrent booking behavior against PostgreSQL.
2. **Knowledge engine.** Add extraction, chunking, duplicate detection, retrieval and citations, plus an evaluation set for answerable and unsupported questions.
3. **Text agent.** Add persistent conversations, routing, validated tools, confirmation and idempotency, escalation, summaries, and execution records.
4. **Browser voice.** Add microphone access, WebSocket transport, turn detection, interruption, transcripts, consent for storage, and latency measurement. Inbound telephony is optional after browser verification.
5. **Dashboard and deployment.** Add management screens, authentication, authorization, rate limits, retention, containerized deployment, CI, end-to-end evaluation, and portfolio documentation.
