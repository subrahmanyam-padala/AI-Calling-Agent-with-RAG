# AI Calling Agent with RAG

A voice support agent for real estate. The demo covers property search, live rental availability, pricing, business policies, viewing appointments, and escalation to human support. Module 1 delivers the business API and its PostgreSQL schema. See [BUILD_STATE.md](BUILD_STATE.md) for verification results and the current approval gate.

## Architecture

```mermaid
flowchart LR
    UI[React voice client and dashboard] -->|REST| API[FastAPI modular monolith]
    UI <-->|WebSocket audio and transcripts| Voice[Voice session and turn detection]
    Voice <--> Speech[STT and TTS interfaces]
    Voice --> Agent[LangGraph conversation workflow]
    API --> Agent
    API --> Business[Property and appointment services]
    Agent --> Business
    Agent --> Knowledge[LangChain ingestion and retrieval]
    Agent <--> LLM[LLM interface and Gemini adapter]
    Knowledge <--> LLM
    Business <--> DB[(PostgreSQL)]
    Knowledge <--> DB
    Agent <--> DB
```

FastAPI, the business services, and PostgreSQL form the Module 1 runtime. Later modules add the other components to the same backend process. Live inventory and appointment results come from PostgreSQL. The knowledge pipeline provides cited evidence for policies and FAQs. The agent will route requests to the appropriate source and require customer confirmation before it creates an appointment.

The planned knowledge flow is upload, extraction, normalization, chunking, embedding, and pgvector indexing. Retrieval will supply source name, page where applicable, and chunk ID. Generation will use retrieved text as evidence and return a fallback when evidence is insufficient. The planned voice flow is browser audio, streaming transcription, turn detection, agent execution, and synthesized playback. Speech and LLM providers will sit behind interfaces and the voice pipeline will support interruption and a local mock provider.

## Layout

```text
backend/
  app/
    main.py          FastAPI factory and health checks
    core/            Settings, structured logging, and error responses
    db/              SQLAlchemy models, sessions, and the catalog seed
    properties/      Search, details, and current availability
    appointments/    Viewing creation and lookup
  migrations/        Alembic environment and versioned schema
  tests/             API and PostgreSQL integration tests
  requirements*.txt  Runtime and test dependencies
compose.yaml         Local PostgreSQL for Docker Desktop
```

The subsequent layout adds `backend/app/knowledge/`, `backend/app/agent/`, and `backend/app/voice/`. The React and TypeScript app will live under `frontend/` and use Vite for local development and builds.

## Database design

| Table | Relationships and invariants |
| --- | --- |
| `properties` | Unique slug, location, description, and amenities. |
| `property_units` | Property foreign key and unique unit number within a property. Rent uses a fixed-precision decimal and a currency code. |
| `availability` | At most one current row per unit. `available_from` is required for `available` and absent for the other states. A missing row means availability is unknown. |
| `customers` | Unique normalized email. Booking gets or creates this row inside the appointment transaction. |
| `appointments` | Unit and customer foreign keys. Two GiST exclusion constraints protect each confirmed time range, one per unit and one per customer. |
| `conversations` | Optional customer reference, channel, timestamps, and summary. |
| `messages` | Conversation reference, role, content, and timestamp. Deleting the conversation deletes its messages. |
| `knowledge_documents` | File name, media type, and unique SHA-256 content hash. |

Appointments use timezone-aware timestamps and half-open intervals, so a viewing can start at the instant another ends. The database protects against concurrent overlap even when requests reach separate backend processes. The transaction also locks the unit and availability rows while it verifies that the unit is available by the requested viewing start. If a booking conflicts, the transaction rolls back any new customer it created. [PostgreSQL range constraints](https://www.postgresql.org/docs/18/rangetypes.html#RANGETYPES-CONSTRAINT) · [SQLAlchemy PostgreSQL dialect](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html)

## Local setup with PowerShell and Docker Desktop

Run these commands from the repository root with Python 3.13 installed and the Docker Desktop Linux engine running. Generate `.env` once for a fresh database volume. Keep that file for subsequent starts because PostgreSQL sets the password when the volume is initialized. [Docker Desktop for Windows](https://docs.docker.com/desktop/setup/install/windows-install/) · [PostgreSQL Docker image](https://hub.docker.com/_/postgres)

```powershell
$moduleDbPassword = [guid]::NewGuid().ToString('N')
@"
POSTGRES_DB=calling_agent
POSTGRES_USER=calling_agent
POSTGRES_PORT=55432
POSTGRES_PASSWORD=$moduleDbPassword
DATABASE_URL=postgresql+psycopg://calling_agent:${moduleDbPassword}@127.0.0.1:55432/calling_agent
TEST_DATABASE_URL=postgresql+psycopg://calling_agent:${moduleDbPassword}@127.0.0.1:55432/calling_agent_test
LOG_LEVEL=INFO
"@ | Set-Content -Encoding ascii .env

docker compose up -d --wait db
docker compose exec -T db createdb -U calling_agent calling_agent_test

py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m backend.app.db.seed
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

Run `createdb` once per volume. The catalog seed preserves existing rows and can be rerun. If you already have PostgreSQL, create separate application and test databases and point the two connection URLs at them. The migration role needs permission to install `btree_gist` in `public` or that extension must already be installed. The tests create and clean up their own schema inside the database ending in `_test`. [PostgreSQL `btree_gist`](https://www.postgresql.org/docs/18/btree-gist.html)

| Environment variable | Purpose |
| --- | --- |
| `DATABASE_URL` | Required for the API, seed, and Alembic. Use the `postgresql+psycopg` scheme. |
| `TEST_DATABASE_URL` | Required for integration tests. The database name must end in `_test`. |
| `LOG_LEVEL` | JSON request log level. Defaults to `INFO`. |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PORT` | Compose database name, role, and loopback host port. Defaults are `calling_agent`, `calling_agent`, and `55432`. |
| `POSTGRES_PASSWORD` | Required by Compose for a new local database volume. |

Later modules will introduce `GEMINI_API_KEY` and model and chunk settings for RAG, speech provider and browser origin settings for voice, and administrator, retention, and deployment settings for the dashboard. Module 1 requires no paid provider account.

## Business API

Open Swagger at `http://127.0.0.1:8000/docs` or fetch the schema from `/openapi.json`. The Module 1 API listens on loopback and assumes fictional demo data because authorization is scheduled for Module 5.

| Method and path | Behavior |
| --- | --- |
| `GET /api/v1/properties` | Search by `q`, `city`, `bedrooms`, `currency`, `max_monthly_rent`, and `available_only`. Use `limit` and `offset` for pagination. Provide a currency with any rent ceiling. Unit filters must match the same unit. |
| `GET /api/v1/properties/{property_id}` | Get location, amenities, unit sizes, and monthly rents. Decimal prices are serialized as strings. |
| `GET /api/v1/properties/{property_id}/availability` | Return live unit status, `available_now`, and the recorded availability date when known. |
| `POST /api/v1/appointments` | Send `unit_id`, `customer` with `name` and `email`, and timezone-aware `starts_at` and `ends_at`. A viewing must start in the future and last 15–120 minutes. Success returns `201` and a `Location` header. An overlap or unavailable unit returns `409`. |
| `GET /api/v1/appointments/{appointment_id}` | Retrieve the appointment time, unit, and status by its UUID. |
| `GET /health/live` | Verify the HTTP process can respond. |
| `GET /health/ready` | Verify PostgreSQL and the business schema are reachable. |

## Dependency rationale

The exact Module 1 pins are in the two requirements files. The direct pins were checked against maintainer documentation and installed together on Python 3.13. PostgreSQL 18 is shared by the local Compose setup and the native verification environment.

| Dependency | Role |
| --- | --- |
| FastAPI and Uvicorn | ASGI routing, dependency injection, OpenAPI, and the HTTP server. [FastAPI version guidance](https://fastapi.tiangolo.com/deployment/versions/) · [Uvicorn](https://www.uvicorn.org/) |
| Pydantic, Pydantic Settings, and email-validator | Validate payloads, serialize responses, load environment settings, and validate contact email syntax. [Pydantic settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/) · [Pydantic email types](https://docs.pydantic.dev/latest/api/networks/#pydantic.networks.EmailStr) |
| SQLAlchemy and Psycopg | ORM mappings, transactions, PostgreSQL-specific SQL, and a binary PostgreSQL driver for Windows. [SQLAlchemy PostgreSQL dialect](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html) · [Psycopg installation](https://www.psycopg.org/psycopg3/docs/basic/install.html) |
| Alembic | Versioned schema changes, including PostgreSQL extensions and constraints. [Alembic](https://alembic.sqlalchemy.org/en/latest/front.html) |
| Pytest and HTTPX2 | Run PostgreSQL integration tests and drive the FastAPI test client. [FastAPI testing](https://fastapi.tiangolo.com/tutorial/testing/) · [HTTPX2](https://pydantic.dev/docs/httpx2/) |

LangChain will handle document processing and retrieval, pgvector will store embeddings alongside source metadata, and LangGraph will manage bounded agent execution and state. Gemini is the planned default LLM. Deepgram and ElevenLabs are the candidate speech adapters. Their package versions will be selected when the corresponding module is implemented and verified.

## Implementation gates

1. **Backend foundation.** Verify migrations, seed data, business APIs, and concurrent booking behavior against PostgreSQL.
2. **Knowledge engine.** Add extraction, chunking, duplicate detection, retrieval and citations, plus an evaluation set for answerable and unsupported questions.
3. **Text agent.** Add persistent conversations, routing, validated tools, confirmation and idempotency, escalation, summaries, and execution records.
4. **Browser voice.** Add microphone access, WebSocket transport, turn detection, interruption, transcripts, consent for storage, and latency measurement. Inbound telephony is optional after browser verification.
5. **Dashboard and deployment.** Add management screens, authentication, authorization, rate limits, retention, containerized deployment, CI, end-to-end evaluation, and portfolio documentation.
