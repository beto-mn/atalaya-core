from alembic import context
from sqlalchemy import Connection

from atalaya_core.config import Settings
from atalaya_core.db import create_db_engine

config = context.config


def _run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=None)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # The app passes its own connection. Without one (the `alembic` CLI), open it
    # from the same settings the app uses.
    connection: Connection | None = config.attributes.get("connection")
    if connection is not None:
        _run_migrations(connection)
        return
    engine = create_db_engine(Settings().db_path)
    try:
        with engine.begin() as new_connection:
            _run_migrations(new_connection)
    finally:
        engine.dispose()


run_migrations_online()
