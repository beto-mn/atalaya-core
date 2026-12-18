from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic.networks import IPvAnyNetwork
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings, read from `ATALAYA_*` environment variables.

    List settings are read from the environment as JSON arrays.
    """

    model_config = SettingsConfigDict(env_prefix="ATALAYA_", extra="forbid")

    env: Literal["dev", "prod"] = "dev"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    db_path: Path = Path("/data/atalaya.db")
    # Request checks (BR-SEC-001 to 005). An empty list rejects every request.
    allowed_networks: list[IPvAnyNetwork] = Field(
        default=["127.0.0.0/8", "::1/128"], validate_default=True
    )
    allowed_hosts: list[str] = ["localhost:9000", "127.0.0.1:9000"]
    allowed_origins: list[str] = ["http://localhost:9000", "http://127.0.0.1:9000"]
    trusted_proxies: list[IPvAnyNetwork] = []
    # Radar sources: a JSON file kept outside the repo. Unset means no capture jobs.
    radar_sources_path: Path | None = None
