# Build state

## Module 1 · Backend foundation and business APIs

Completed on December 7, 2026. Module 2 is awaiting `CONTINUE`.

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

## Pending work and known limitations

- Module 2 adds document ingestion, pgvector, citations, and measured retrieval and grounding evaluation.
- Module 3 adds the stateful text agent, confirmation, idempotent tool execution, persistent history, summaries, and escalation.
- Module 4 adds WebSocket voice and measures latency. Module 5 adds management, access controls, data retention, deployment, and end-to-end evaluation.
- The Module 1 API is intended for loopback use with fictional data. It exposes viewing creation and lookup without authentication. Viewing cancellation and business hours are outside the current API.
- The booking model assumes each unit and each customer can have one confirmed viewing at a time. Availability is one current record per unit.

The recommended commit message is `feat: build real estate business API foundation`.
