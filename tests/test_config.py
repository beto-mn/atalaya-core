from ipaddress import ip_network
from pathlib import Path

import pytest
from pydantic import ValidationError
from pydantic_settings import SettingsError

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


def test_request_check_settings_default_to_loopback_and_the_dashboard_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("NETWORKS", "HOSTS", "ORIGINS"):
        monkeypatch.delenv(f"ATALAYA_ALLOWED_{name}", raising=False)
    monkeypatch.delenv("ATALAYA_TRUSTED_PROXIES", raising=False)

    settings = Settings()

    assert settings.allowed_networks == [ip_network("127.0.0.0/8"), ip_network("::1/128")]
    assert settings.allowed_hosts == ["localhost:9000", "127.0.0.1:9000"]
    assert settings.allowed_origins == ["http://localhost:9000", "http://127.0.0.1:9000"]
    assert settings.trusted_proxies == []


def test_request_check_settings_read_json_lists_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ATALAYA_ALLOWED_NETWORKS", '["192.168.1.0/24", "fd00::/8"]')
    monkeypatch.setenv("ATALAYA_ALLOWED_HOSTS", '["atalaya.example:9000"]')
    monkeypatch.setenv("ATALAYA_ALLOWED_ORIGINS", '["http://atalaya.example:9000"]')
    monkeypatch.setenv("ATALAYA_TRUSTED_PROXIES", '["172.18.0.5"]')

    settings = Settings()

    assert settings.allowed_networks == [ip_network("192.168.1.0/24"), ip_network("fd00::/8")]
    assert settings.allowed_hosts == ["atalaya.example:9000"]
    assert settings.allowed_origins == ["http://atalaya.example:9000"]
    assert settings.trusted_proxies == [ip_network("172.18.0.5/32")]


def test_an_empty_list_is_accepted_and_means_nothing_is_allowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ATALAYA_ALLOWED_HOSTS", "[]")

    assert Settings().allowed_hosts == []


def test_an_invalid_network_is_rejected_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ATALAYA_ALLOWED_NETWORKS", '["not-a-network"]')

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize("value", ["192.168.1.0/24", "", "a,b"])
def test_a_list_that_is_not_json_is_rejected_at_startup(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("ATALAYA_ALLOWED_NETWORKS", value)

    with pytest.raises(SettingsError):
        Settings()


def test_timezone_defaults_to_utc(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ATALAYA_TIMEZONE", raising=False)

    assert Settings().timezone == "UTC"


def test_timezone_reads_an_iana_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ATALAYA_TIMEZONE", "America/Mexico_City")

    assert Settings().timezone == "America/Mexico_City"


@pytest.mark.parametrize("name", ["Mars/Base", "Europe", "", "../etc/passwd"])
def test_an_unknown_timezone_stops_the_app_at_startup(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setenv("ATALAYA_TIMEZONE", name)

    with pytest.raises(ValidationError):
        Settings()


def test_the_judgment_settings_have_safe_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "ATALAYA_JUDGMENT_CONFIG_PATH",
        "ATALAYA_ANTHROPIC_API_KEY",
        "ATALAYA_JUDGMENT_MODEL",
        "ATALAYA_JUDGMENT_DAILY_CAP",
    ):
        monkeypatch.delenv(name, raising=False)

    settings = Settings()

    assert settings.judgment_config_path is None
    assert settings.anthropic_api_key is None
    assert settings.judgment_model == "claude-sonnet-5-5"
    assert settings.judgment_daily_cap == 100


def test_the_judgment_settings_come_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("ATALAYA_JUDGMENT_CONFIG_PATH", str(tmp_path / "judgment.json"))
    monkeypatch.setenv("ATALAYA_ANTHROPIC_API_KEY", "synthetic-key-value")
    monkeypatch.setenv("ATALAYA_JUDGMENT_MODEL", "another-model")
    monkeypatch.setenv("ATALAYA_JUDGMENT_DAILY_CAP", "25")

    settings = Settings()

    assert settings.judgment_config_path == tmp_path / "judgment.json"
    assert settings.judgment_model == "another-model"
    assert settings.judgment_daily_cap == 25
    assert settings.anthropic_api_key is not None
    assert settings.anthropic_api_key.get_secret_value() == "synthetic-key-value"


def test_the_api_key_never_shows_in_the_representation_of_the_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ATALAYA_ANTHROPIC_API_KEY", "synthetic-key-value")

    settings = Settings()

    assert "synthetic-key-value" not in repr(settings)
    assert "synthetic-key-value" not in settings.model_dump_json()


@pytest.mark.parametrize("cap", ["0", "-1", "many"])
def test_an_invalid_daily_cap_stops_the_app_at_startup(
    monkeypatch: pytest.MonkeyPatch, cap: str
) -> None:
    monkeypatch.setenv("ATALAYA_JUDGMENT_DAILY_CAP", cap)

    with pytest.raises(ValidationError):
        Settings()
