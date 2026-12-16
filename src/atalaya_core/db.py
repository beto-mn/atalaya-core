from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Any

from alembic import command
from alembic.config import Config
from fastapi import Depends, Request
from sqlalchemy import URL, Engine, event
from sqlmodel import Session, create_engine

BUSY_TIMEOUT_MS = 5000
MIGRATIONS_LOCATION = "atalaya_core:migrations"
MIGRATION_FAILED = "migration_failed"


class MigrationError(Exception):
    """Applying the migrations failed. Carries only a code: never paths or driver messages."""


def _configure_connection(dbapi_connection: Any, _connection_record: Any) -> None:
    # Runs when the pool opens a connection, outside any transaction: SQLite cannot
    # change the journal mode inside one.
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


def create_db_engine(path: Path) -> Engine:
    engine = create_engine(URL.create("sqlite", database=str(path)))
    event.listen(engine, "connect", _configure_connection)
    return engine


def get_session(request: Request) -> Iterator[Session]:
    engine: Engine = request.app.state.engine
    with Session(engine) as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session)]


def alembic_config() -> Config:
    config = Config()
    config.set_main_option("script_location", MIGRATIONS_LOCATION)
    return config


def run_migrations(engine: Engine) -> None:
    config = alembic_config()
    try:
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
    except Exception:
        # BR-SEC-006: the original message can carry the database path.
        raise MigrationError(MIGRATION_FAILED) from None
