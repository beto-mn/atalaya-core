import logging
import sqlite3
import traceback
from collections.abc import Callable
from pathlib import Path

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, text
from sqlmodel import Session, select

from atalaya_core import db
from atalaya_core.config import Settings
from atalaya_core.db import (
    BUSY_TIMEOUT_MS,
    MIGRATION_FAILED,
    MigrationError,
    SessionDep,
    alembic_config,
    create_db_engine,
    run_migrations,
)
from atalaya_core.main import create_app


def _alembic_head() -> str | None:
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def _applied_versions(db_path: Path) -> list[str]:
    with sqlite3.connect(db_path) as connection:
        rows = connection.execute("SELECT version_num FROM alembic_version").fetchall()
    return [row[0] for row in rows]


def _pragmas(connection: Connection) -> tuple[str, int, int]:
    return (
        connection.execute(text("PRAGMA journal_mode")).scalar_one(),
        connection.execute(text("PRAGMA busy_timeout")).scalar_one(),
        connection.execute(text("PRAGMA foreign_keys")).scalar_one(),
    )


def test_every_connection_enables_wal_busy_timeout_and_foreign_keys(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db_path = tmp_path / "pragmas.db"
    # Not the sqlite3 driver's own default (5000), so the value must come from our PRAGMA.
    own_busy_timeout_ms = BUSY_TIMEOUT_MS + 1234
    monkeypatch.setattr(db, "BUSY_TIMEOUT_MS", own_busy_timeout_ms)
    engine = create_db_engine(db_path)
    try:
        # Migrating first opens the first connection inside a transaction scope, which
        # is where changing the journal mode would fail if it were not done on connect.
        run_migrations(engine)
        # The first connection stays open, so the pool must open a second, new one.
        with engine.connect() as first, engine.connect() as second:
            first_pragmas = _pragmas(first)
            second_pragmas = _pragmas(second)
    finally:
        engine.dispose()

    assert first_pragmas == ("wal", own_busy_timeout_ms, 1)
    assert second_pragmas == ("wal", own_busy_timeout_ms, 1)
    with sqlite3.connect(db_path) as raw_connection:
        # WAL is stored in the file, so a plain connection sees it too.
        assert raw_connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)


def test_startup_applies_migrations_up_to_head(settings: Settings, client: TestClient) -> None:
    assert client.get("/api/health").status_code == 200
    assert _applied_versions(settings.db_path) == [_alembic_head()]


def test_alembic_without_a_connection_uses_the_configured_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db_path = tmp_path / "from-settings.db"
    monkeypatch.setenv("ATALAYA_DB_PATH", str(db_path))

    command.upgrade(alembic_config(), "head")

    assert _applied_versions(db_path) == [_alembic_head()]


def test_failed_migration_stops_startup_and_logs_only_the_error_code(
    tmp_path: Path,
    make_client: Callable[[FastAPI], TestClient],
    caplog: pytest.LogCaptureFixture,
) -> None:
    # A real failure: SQLite cannot create the file when its parent directory is missing.
    settings = Settings(db_path=tmp_path / "missing" / "atalaya.db")

    with caplog.at_level(logging.DEBUG), pytest.raises(MigrationError) as raised:
        make_client(create_app(settings))

    assert str(raised.value) == MIGRATION_FAILED
    assert "startup_failed error_code=migration_failed" in caplog.text
    assert str(tmp_path) not in caplog.text
    # What an ASGI server prints when the lifespan fails: the exception with its chain.
    printed = "".join(traceback.format_exception(raised.value))
    assert str(tmp_path) not in printed


def test_each_request_gets_its_own_session_and_closes_it(
    settings: Settings, make_client: Callable[[FastAPI], TestClient]
) -> None:
    app = create_app(settings)
    sessions: list[Session] = []

    @app.get("/api/test/session")
    def use_session(session: SessionDep) -> dict[str, bool]:
        sessions.append(session)
        session.exec(select(1)).one()
        return {"in_transaction": session.in_transaction()}

    client = make_client(app)

    assert client.get("/api/test/session").json() == {"in_transaction": True}
    assert client.get("/api/test/session").json() == {"in_transaction": True}

    assert len(sessions) == 2
    assert sessions[0] is not sessions[1]
    assert not any(session.in_transaction() for session in sessions)


def test_migration_error_does_not_chain_a_message_that_carries_the_path(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    # SQLite's own error for a missing directory does not name the path, but other driver
    # errors can. Alembic is the external boundary here: it raises one that does.
    def fail_with_path(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError(f"cannot open {settings.db_path}")

    monkeypatch.setattr(command, "upgrade", fail_with_path)
    engine = create_db_engine(settings.db_path)
    try:
        with pytest.raises(MigrationError) as raised:
            run_migrations(engine)
    finally:
        engine.dispose()

    printed = "".join(traceback.format_exception(raised.value))
    assert str(settings.db_path) not in printed
