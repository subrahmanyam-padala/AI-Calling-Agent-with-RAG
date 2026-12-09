from secrets import token_urlsafe
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from backend.app.core.config import Settings
from backend.app.db.seed import seed_catalog
from backend.app.db.session import make_engine
from backend.app.main import create_app


class IntegrationSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TEST_DATABASE_", env_file=".env", extra="ignore")

    url: SecretStr | None = None


@pytest.fixture(scope="session")
def db_url():
    value = IntegrationSettings().url
    if not value:
        pytest.fail("Set TEST_DATABASE_URL to a dedicated PostgreSQL database ending in _test.")
    url = make_url(value.get_secret_value())
    if url.drivername != "postgresql+psycopg" or not (url.database or "").endswith("_test"):
        pytest.fail("TEST_DATABASE_URL must use postgresql+psycopg and name a database ending in _test.")
    return url


@pytest.fixture(scope="session")
def migrated_url(db_url):
    schema = f"pytest_{uuid4().hex}"
    admin_engine = make_engine(db_url)
    url = db_url.update_query_dict({"options": f"-c search_path={schema},public"})
    engine = make_engine(url)
    try:
        with admin_engine.begin() as connection:
            connection.execute(text(f"CREATE SCHEMA {schema}"))
        with engine.begin() as connection:
            config = Config("alembic.ini")
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        yield url
    finally:
        engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        admin_engine.dispose()


@pytest.fixture(scope="session")
def engine(migrated_url):
    engine = make_engine(migrated_url)
    yield engine
    engine.dispose()


@pytest.fixture
def sign_in():
    def authenticate(client):
        password = client.app.state.settings.admin_password.get_secret_value()
        response = client.post("/api/v1/admin/login", json={"password": password}, headers={"X-Admin-Request": "1"})
        assert response.status_code == 204, response.text
        client.headers["X-Admin-Request"] = "1"
        return client

    return authenticate


@pytest.fixture(scope="session")
def admin_password():
    return SecretStr(token_urlsafe(32))


@pytest.fixture
def client(engine, migrated_url, sign_in, admin_password):
    with Session(engine) as session, session.begin():
        session.execute(text("TRUNCATE properties, customers CASCADE"))
        seed_catalog(session)
    settings = Settings(
        database_url=SecretStr(migrated_url.render_as_string(hide_password=False)),
        admin_password=admin_password,
        admin_cookie_secure=False,
        voice_stt_provider="mock",
        voice_tts_provider="browser",
        agent_router="local",
        rag_answer_provider="local",
    )
    with TestClient(create_app(settings)) as client:
        yield sign_in(client)
