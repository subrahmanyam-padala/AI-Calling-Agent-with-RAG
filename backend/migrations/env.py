from alembic import context
from sqlalchemy import pool

from backend.app.core.config import get_settings
from backend.app.db.models import Base
from backend.app.db.session import make_engine


def run_online(connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    context.configure(dialect_name="postgresql", target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    connection = context.config.attributes.get("connection")
    if connection is not None:
        run_online(connection)
    else:
        engine = make_engine(get_settings().database_url.get_secret_value())
        try:
            with engine.connect() as connection:
                run_online(connection)
        finally:
            engine.dispose()
