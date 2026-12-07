# Build state

## Module 2 · RAG Knowledge Engine

Completed on December 7, 2026. Module 3 is awaiting `CONTINUE`.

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
- Module 3 adds the LangGraph text agent, live tools, confirmation, idempotent execution, persistent conversation history, summaries, and escalation.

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
