import logging
import re

import pytest

from atalaya_core.config import Settings
from atalaya_core.main import LOG_HANDLER_NAME, create_app


@pytest.fixture
def app_logger(monkeypatch: pytest.MonkeyPatch) -> logging.Logger:
    """The `atalaya_core` logger without the handler other tests already added to it."""
    logger = logging.getLogger("atalaya_core")
    monkeypatch.setattr(logger, "handlers", [])
    monkeypatch.setattr(logger, "level", logger.level)
    return logger


def test_app_logs_go_to_stdout_with_time_level_name_and_message(
    app_logger: logging.Logger, settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    create_app(settings)

    logging.getLogger("atalaya_core.example").info("job_started kind=capture")

    line = capsys.readouterr().out.strip()
    assert re.fullmatch(
        r"\d{4}-\d{2}-\d{2} [\d:,]+ INFO atalaya_core\.example job_started kind=capture", line
    )


def test_log_level_setting_filters_the_records(
    app_logger: logging.Logger, settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    create_app(Settings(db_path=settings.db_path, log_level="WARNING"))

    logging.getLogger("atalaya_core.example").info("not_shown")
    logging.getLogger("atalaya_core.example").warning("shown")

    out = capsys.readouterr().out
    assert "not_shown" not in out
    assert "WARNING atalaya_core.example shown" in out


def test_creating_the_app_twice_adds_one_handler(
    app_logger: logging.Logger, settings: Settings
) -> None:
    create_app(settings)
    create_app(settings)

    assert [h.get_name() for h in app_logger.handlers] == [LOG_HANDLER_NAME]
