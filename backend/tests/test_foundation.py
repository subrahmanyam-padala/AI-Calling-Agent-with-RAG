from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.core.config import Settings
from backend.app.db.models import Availability, Property, PropertyUnit
from backend.app.db.seed import seed_catalog
from backend.app.main import create_app


def test_health_swagger_and_openapi(client):
    assert client.get("/health/live").json() == {"status": "ok"}
    assert client.get("/health/ready").json() == {"status": "ready"}
    docs = client.get("/docs")
    assert docs.status_code == 200
    assert "Swagger UI" in docs.text
    paths = client.get("/openapi.json").json()["paths"]
    assert "post" in paths["/api/v1/appointments"]
    assert "get" in paths["/api/v1/properties/{property_id}/availability"]


def test_missing_route_response_is_correlated(client):
    response = client.get("/does-not-exist")
    assert response.status_code == 404
    assert response.headers["X-Request-ID"] == response.json()["error"]["request_id"]


def test_liveness_survives_database_connection_failure(db_url):
    missing = db_url.set(database=f"missing_{uuid4().hex}")
    settings = Settings(database_url=SecretStr(missing.render_as_string(hide_password=False)))
    with TestClient(create_app(settings)) as client:
        assert client.get("/health/live").status_code == 200
        response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"


def test_readiness_checks_schema(db_url):
    missing = db_url.update_query_dict({"options": f"-c search_path=missing_{uuid4().hex}"})
    settings = Settings(database_url=SecretStr(missing.render_as_string(hide_password=False)))
    with TestClient(create_app(settings)) as client:
        response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_not_migrated"


def test_seeding_is_repeatable(client, engine):
    with Session(engine) as session, session.begin():
        seed_catalog(session)
        seed_catalog(session)
        assert session.scalar(select(func.count()).select_from(Property)) == 3
        assert session.scalar(select(func.count()).select_from(PropertyUnit)) == 7
        assert session.scalar(select(func.count()).select_from(Availability)) == 7
