# AI Calling Agent with RAG

A voice support agent for real estate. The current backend covers property search, live rental availability, viewing appointments, and document-grounded answers about business policies and FAQs. See [BUILD_STATE.md](BUILD_STATE.md) for verification results and the current approval gate.

## Architecture

```mermaid
flowchart LR
    UI[React voice client and dashboard] -->|REST| API[FastAPI modular monolith]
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
```

FastAPI runs the business services and knowledge engine in one backend process. Live inventory and appointment results come from PostgreSQL. The knowledge engine provides cited evidence for policies and FAQs. The planned agent will route requests to the appropriate source and require customer confirmation before it creates an appointment.

The planned voice flow is browser audio, streaming transcription, turn detection, agent execution, and synthesized playback. Speech providers will sit behind interfaces, and the voice pipeline will support interruption and a local mock provider.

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
  knowledge_samples/ Fictional policies, amenities, pricing rules, and FAQs
  migrations/        Alembic environment and versioned schema
  tests/             API and PostgreSQL integration tests
  requirements*.txt  Runtime and test dependencies
compose.yaml         Local PostgreSQL for Docker Desktop
```

Later modules add `backend/app/agent/` and `backend/app/voice/`. The React and TypeScript app will live under `frontend/` and use Vite for local development and builds.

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
| `knowledge_chunks` | Document foreign key, per-document ordinal, nullable PDF page, normalized text, and a 384-dimensional pgvector embedding. |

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
.\.venv\Scripts\python.exe -m backend.app.knowledge.seed
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

If you already set up Module 1, reuse your `.env` and database volume. Rerun `docker compose up -d --wait db` to use the pgvector image, install the updated dependencies, apply the migration, and run the knowledge seed. Run `createdb` once per volume. Both seeds can be rerun. The first knowledge seed or query downloads the public BGE embedding model. The local answer path and tests can then run from the model cache without a paid API.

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
| `GEMINI_API_KEY`, `GEMINI_MODEL` | API key required for Gemini mode and optional model override. The default is `gemini-3.1-flash-lite`. |

## API

Open Swagger at `http://127.0.0.1:8000/docs` or fetch the schema from `/openapi.json`. Run the current API on loopback with fictional data because access controls are scheduled for Module 5.

| Method and path | Behavior |
| --- | --- |
| `GET /api/v1/properties` | Search by `q`, `city`, `bedrooms`, `currency`, `max_monthly_rent`, and `available_only`. Use `limit` and `offset` for pagination. Provide a currency with any rent ceiling. Unit filters must match the same unit. |
| `GET /api/v1/properties/{property_id}` | Get location, amenities, unit sizes, and monthly rents. Decimal prices are serialized as strings. |
| `GET /api/v1/properties/{property_id}/availability` | Return live unit status, `available_now`, and the recorded availability date when known. |
| `POST /api/v1/appointments` | Send `unit_id`, `customer` with `name` and `email`, and timezone-aware `starts_at` and `ends_at`. A viewing must start in the future and last 15–120 minutes. Success returns `201` and a `Location` header. An overlap or unavailable unit returns `409`. |
| `GET /api/v1/appointments/{appointment_id}` | Retrieve the appointment time, unit, and status by its UUID. |
| `POST /api/v1/knowledge/documents` | Upload `file` as multipart PDF, UTF-8 TXT, or UTF-8 Markdown (`.md`). A new document returns `201`. The same bytes return `200` with the existing document ID and `duplicate: true`. |
| `POST /api/v1/knowledge/retrieve` | Send `question` and optionally `top_k` (default `5`, maximum `20`). Returns chunks ranked by exact cosine similarity with filename, PDF page, and chunk ID. |
| `POST /api/v1/knowledge/answer` | Send `question`. Returns an extractive answer and citations, or `insufficient_evidence` with an empty citation list. |
| `GET /health/live` | Verify the HTTP process can respond. |
| `GET /health/ready` | Verify PostgreSQL and the business and knowledge schemas are reachable. |

## Knowledge engine

Upload limits are 5 MiB, 50 PDF pages, 200,000 normalized characters, and 500 chunks per document. PDF extraction preserves one-based page numbers and requires a text layer. TXT and Markdown citations use `null` for the page. LangChain splits each page independently. A unique content hash and a database transaction keep the document and its chunks consistent, including when identical uploads arrive concurrently.

pgvector ranks chunks by exact cosine similarity. The answer flow applies an evidence threshold and checks that useful query terms appear in the selected excerpt. That guard favors abstention when a retrieved passage mentions the subject but lacks the requested fact. It can also reject a heavily paraphrased question. The server assembles answers from verbatim excerpts and populates citation metadata from PostgreSQL. Text from uploaded documents is treated as data, and chunks matching instruction-like patterns are excluded from the answer candidates. In Gemini mode, eligible excerpts and the question are sent to the provider, which returns excerpt IDs without tool access.

```powershell
curl.exe -F 'file=@backend/knowledge_samples/pricing-rules.md' 'http://127.0.0.1:8000/api/v1/knowledge/documents'

$ragBody = @{ question = 'How much is the standard security deposit?' } | ConvertTo-Json -Compress
Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/knowledge/answer' -Method Post -ContentType 'application/json' -Body $ragBody

.\.venv\Scripts\python.exe -m pytest -q -s backend/tests/test_knowledge.py::test_knowledge_evaluation
```

The evaluation uses eight answerable and six unsupported questions against the four fictional sample documents. See the [evaluation dataset](backend/tests/data/knowledge_eval.json) and [observed results](BUILD_STATE.md#module-2--rag-knowledge-engine).

## Dependency rationale

The direct dependency pins are in `backend/requirements.txt` and `backend/requirements-dev.txt`. They were checked against maintainer documentation and installed together on Python 3.13. Module 2 uses PostgreSQL 18 with the pgvector extension.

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

LangGraph will manage bounded agent execution and state. Deepgram and ElevenLabs are the candidate speech adapters. Their package versions will be selected when the corresponding module is implemented and verified.

## Implementation gates

1. **Backend foundation.** Verify migrations, seed data, business APIs, and concurrent booking behavior against PostgreSQL.
2. **Knowledge engine.** Add extraction, chunking, duplicate detection, retrieval and citations, plus an evaluation set for answerable and unsupported questions.
3. **Text agent.** Add persistent conversations, routing, validated tools, confirmation and idempotency, escalation, summaries, and execution records.
4. **Browser voice.** Add microphone access, WebSocket transport, turn detection, interruption, transcripts, consent for storage, and latency measurement. Inbound telephony is optional after browser verification.
5. **Dashboard and deployment.** Add management screens, authentication, authorization, rate limits, retention, containerized deployment, CI, end-to-end evaluation, and portfolio documentation.
