from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings, read from `ATALAYA_*` environment variables."""

    model_config = SettingsConfigDict(env_prefix="ATALAYA_", extra="forbid")

    env: Literal["dev", "prod"] = "dev"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    db_path: Path = Path("/data/atalaya.db")
