from pathlib import Path

import pytest
from pydantic import ValidationError

from atalaya_core.config import Settings


def test_settings_load_without_env_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ATALAYA_ENV", raising=False)
    monkeypatch.delenv("ATALAYA_LOG_LEVEL", raising=False)
    monkeypatch.delenv("ATALAYA_DB_PATH", raising=False)

    settings = Settings()

    assert settings.env == "dev"
    assert settings.log_level == "INFO"
    assert settings.db_path == Path("/data/atalaya.db")


def test_settings_read_prefixed_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("ATALAYA_ENV", "prod")
    monkeypatch.setenv("ATALAYA_LOG_LEVEL", "WARNING")
    monkeypatch.setenv("ATALAYA_DB_PATH", str(tmp_path / "custom.db"))

    settings = Settings()

    assert settings.env == "prod"
    assert settings.log_level == "WARNING"
    assert settings.db_path == tmp_path / "custom.db"


def test_settings_reject_unknown_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ATALAYA_ENV", "staging")

    with pytest.raises(ValidationError):
        Settings()
