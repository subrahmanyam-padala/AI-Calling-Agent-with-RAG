from pathlib import Path

from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.db.session import make_engine
from backend.app.knowledge.documents import CONTENT_TYPES
from backend.app.knowledge.service import make_knowledge_service

SAMPLE_DIRECTORY = Path(__file__).resolve().parents[2] / "knowledge_samples"


def main() -> None:
    settings = get_settings()
    engine = make_engine(settings.database_url.get_secret_value())
    knowledge = make_knowledge_service(settings)
    try:
        with Session(engine) as session:
            for path in sorted(SAMPLE_DIRECTORY.iterdir()):
                if path.suffix.lower() in CONTENT_TYPES and path.is_file():
                    result = knowledge.ingest(session, path.name, path.read_bytes())
                    status = "already indexed" if result.duplicate else "indexed"
                    print(f"{path.name}: {status} ({result.chunk_count} chunks)")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
