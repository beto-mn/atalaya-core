import json
import sqlite3
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from atalaya_core.db import alembic_config, create_db_engine
from atalaya_core.radar.models import CapturedItem

DIAGRAM = Path(__file__).parent.parent / "docs" / "diagrams" / "radar.erd.json"
CAPTURED_AT = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)


def make_item(**overrides: object) -> CapturedItem:
    fields: dict[str, object] = {
        "source_id": "src_example_blog",
        "platform": "web",
        "url": "https://blog.example.com/posts/one",
        "url_normalized": "https://blog.example.com/posts/one",
        "captured_at": CAPTURED_AT,
        "origin": "auto",
    }
    fields.update(overrides)
    return CapturedItem(**fields)  # type: ignore[arg-type]


def insert(engine: Engine, item: CapturedItem) -> None:
    with Session(engine) as session:
        session.add(item)
        session.commit()


def test_the_migration_creates_a_table_with_the_columns_of_the_model(engine: Engine) -> None:
    with engine.connect() as connection:
        rows = connection.execute(text("PRAGMA table_info(captured_item)")).all()

    table = CapturedItem.__table__  # type: ignore[attr-defined]
    expected = {column.name for column in table.columns}
    assert {row.name for row in rows} == expected
    assert {row.name: row.pk for row in rows}["id"] == 1
    # The columns a capture cannot do without.
    required = {row.name for row in rows if row.notnull}
    assert required == {
        "id",
        "source_id",
        "platform",
        "url",
        "url_normalized",
        "captured_at",
        "origin",
        "state",
        "priority_status",
    }
    assert required == {c.name for c in table.columns if not c.nullable}


def test_a_new_item_starts_unreviewed_with_no_metrics(engine: Engine) -> None:
    item = make_item()
    insert(engine, item)

    with Session(engine) as session:
        stored = session.exec(select(CapturedItem)).one()
    assert stored.state == "unreviewed"
    assert stored.captured_at == CAPTURED_AT
    assert (stored.views, stored.likes, stored.comments, stored.outlier_ratio) == (None,) * 4


def test_a_new_item_is_pending_judgment_with_no_scores(engine: Engine) -> None:
    insert(engine, make_item())

    with Session(engine) as session:
        stored = session.exec(select(CapturedItem)).one()
    assert stored.priority_status == "pending_judgment"
    assert (stored.performance_score, stored.priority_score, stored.priority_computed_at) == (
        None,
    ) * 3


def test_the_database_rejects_a_second_item_with_the_same_normalized_url(engine: Engine) -> None:
    insert(engine, make_item(url="https://blog.example.com/posts/one/"))

    with pytest.raises(IntegrityError):
        insert(engine, make_item(url="https://blog.example.com/posts/one?utm_source=x"))


@pytest.mark.parametrize(
    "bad",
    [
        {"platform": "myspace"},
        {"market": "fr"},
        {"format": "poem"},
        {"origin": "robot"},
        {"state": "approved"},
        {"priority_status": "great"},
    ],
)
def test_the_database_rejects_a_value_outside_a_closed_list(
    engine: Engine, bad: dict[str, str]
) -> None:
    with pytest.raises(IntegrityError):
        insert(engine, make_item(**bad))


@pytest.mark.parametrize(
    "good",
    [
        {"platform": "google_trends", "format": "trend", "market": "mx"},
        {"platform": "creative_center", "origin": "manual", "state": "idea"},
        {"format": None, "market": None},
        {"priority_status": "ok"},
        {"priority_status": "no_performance_data"},
        {"priority_status": "pending_judgment"},
    ],
)
def test_the_database_accepts_every_value_of_the_closed_lists(
    engine: Engine, good: dict[str, str | None]
) -> None:
    insert(engine, make_item(**good))


def test_the_note_has_no_length_limit_in_the_database(engine: Engine) -> None:
    long_note = "n" * 50_000

    insert(engine, make_item(note=long_note))

    with engine.connect() as connection:
        stored = connection.execute(text("SELECT length(note) FROM captured_item")).scalar_one()
    assert stored == len(long_note)


def test_the_migration_creates_the_indexes_the_api_lists_by(engine: Engine) -> None:
    with engine.connect() as connection:
        indexes = {
            row.name: row.sql
            for row in connection.execute(
                text("SELECT name, sql FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL")
            )
        }

    assert "(state)" in indexes["ix_captured_item_state"]
    assert "(outlier_ratio, id)" in indexes["ix_captured_item_outlier_ratio_id"]
    assert "(COALESCE(published_at, captured_at), id)" in indexes["ix_captured_item_recent_id"]
    assert "(priority_score, id)" in indexes["ix_captured_item_priority_score_id"]


def test_the_recent_index_is_used_to_list_by_publication_or_capture_date(engine: Engine) -> None:
    with engine.connect() as connection:
        plan = " ".join(
            row.detail
            for row in connection.execute(
                text(
                    "EXPLAIN QUERY PLAN SELECT id FROM captured_item "
                    "ORDER BY COALESCE(published_at, captured_at) DESC, id DESC"
                )
            )
        )

    assert "ix_captured_item_recent_id" in plan


def test_the_migration_chains_after_the_job_run_table_and_can_be_undone(
    engine: Engine, tmp_path: Path
) -> None:
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0002")

    with sqlite3.connect(tmp_path / "engine.db") as raw:
        tables = {
            row[0] for row in raw.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    assert "captured_item" not in tables
    assert "job_run" in tables


@pytest.fixture
def bare_engine(tmp_path: Path) -> Iterator[Engine]:
    """A database with no migration applied, to run them one revision at a time."""
    engine = create_db_engine(tmp_path / "bare.db")
    yield engine
    engine.dispose()


def migrate(engine: Engine, direction: Callable[[Config, str], None], revision: str) -> None:
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        direction(config, revision)


def captured_item_schema(engine: Engine) -> dict[str, str | None]:
    """The SQL of the table and of every index on it, as SQLite stores it."""
    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT name, sql FROM sqlite_master WHERE tbl_name = 'captured_item'")
        )
        return {row.name: row.sql for row in rows}


PRIORITY_COLUMNS = {
    "performance_score",
    "priority_score",
    "priority_status",
    "priority_computed_at",
}


def test_the_priority_migration_keeps_the_rows_the_checks_and_the_indexes_of_the_table(
    bare_engine: Engine,
) -> None:
    migrate(bare_engine, command.upgrade, "0003")
    with bare_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO captured_item (id, source_id, platform, url, url_normalized, "
                "captured_at, origin, state, outlier_ratio) VALUES ('old', 'src_example_blog', "
                "'web', 'https://blog.example.com/a', 'https://blog.example.com/a', "
                "'2026-12-01 09:00:00', 'auto', 'idea', 2.5)"
            )
        )
    before = captured_item_schema(bare_engine)

    migrate(bare_engine, command.upgrade, "0004")

    after = captured_item_schema(bare_engine)
    # Every index of the previous revision is unchanged, the expression index included.
    assert {name: sql for name, sql in before.items() if name.startswith("ix_")}.items() <= (
        after.items()
    )
    assert "ix_captured_item_priority_score_id" in after
    # Every CHECK of the previous revision is still in the table definition.
    before_table = before["captured_item"] or ""
    assert "CHECK" in before_table
    for line in before_table.splitlines():
        if "CHECK" in line:
            assert line.strip().rstrip(",") in (after["captured_item"] or "")
    with bare_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT state, outlier_ratio, priority_status, performance_score, priority_score, "
                "priority_computed_at FROM captured_item WHERE id = 'old'"
            )
        ).one()
        assert tuple(row) == ("idea", 2.5, "pending_judgment", None, None, None)


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("platform", "myspace"),
        ("state", "approved"),
        ("priority_status", "great"),
    ],
)
def test_after_the_priority_migration_the_database_still_rejects_values_outside_the_lists(
    bare_engine: Engine, column: str, value: str
) -> None:
    migrate(bare_engine, command.upgrade, "0004")
    values = {"platform": "web", "state": "unreviewed", "priority_status": "ok", column: value}

    with pytest.raises(IntegrityError), bare_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO captured_item (id, source_id, platform, url, url_normalized, "
                "captured_at, origin, state, priority_status) VALUES ('x', 'src_example_blog', "
                ":platform, 'https://blog.example.com/a', 'https://blog.example.com/a', "
                "'2026-12-01 09:00:00', 'auto', :state, :priority_status)"
            ),
            values,
        )


def test_undoing_the_priority_migration_restores_the_table_and_keeps_the_rows(
    bare_engine: Engine,
) -> None:
    migrate(bare_engine, command.upgrade, "0003")
    with bare_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO captured_item (id, source_id, platform, url, url_normalized, "
                "captured_at, origin, outlier_ratio) VALUES ('old', 'src_example_blog', 'web', "
                "'https://blog.example.com/a', 'https://blog.example.com/a', "
                "'2026-12-01 09:00:00', 'auto', 2.5)"
            )
        )
    before = captured_item_schema(bare_engine)
    migrate(bare_engine, command.upgrade, "0004")
    with bare_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE captured_item SET priority_score = 30.4, priority_status = 'ok', "
                "performance_score = 0.52"
            )
        )

    migrate(bare_engine, command.downgrade, "0003")

    # The same SQL for the table and for every index, and no priority column left.
    assert captured_item_schema(bare_engine) == before
    with bare_engine.connect() as connection:
        columns = {row.name for row in connection.execute(text("PRAGMA table_info(captured_item)"))}
        assert not columns & PRIORITY_COLUMNS
        assert connection.execute(text("SELECT id, outlier_ratio FROM captured_item")).all() == [
            ("old", 2.5)
        ]
    # And it can be applied again on a database that already had rows.
    migrate(bare_engine, command.upgrade, "0004")
    with bare_engine.connect() as connection:
        columns = {row.name for row in connection.execute(text("PRAGMA table_info(captured_item)"))}
        assert columns >= PRIORITY_COLUMNS


def test_the_diagram_draws_the_columns_of_the_tables_in_the_migration(engine: Engine) -> None:
    diagram = json.loads(DIAGRAM.read_text())
    drawn = {
        entity["id"]: [(a["name"], "NOT NULL" in a["type"]) for a in entity["attributes"]]
        for entity in diagram["entities"]
    }

    with engine.connect() as connection:
        for table in ("captured_item", "job_run"):
            columns = connection.execute(text(f"PRAGMA table_info({table})")).all()
            # `id` is a primary key and `items_new` and `state` have a default: the
            # diagram writes NOT NULL for each of them, as the migration does.
            assert drawn[table] == [
                (row.name, bool(row.notnull) or bool(row.pk)) for row in columns
            ]
