from pathlib import Path
from typing import Literal, Self
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pydantic.networks import IPvAnyNetwork
from pydantic_settings import BaseSettings, SettingsConfigDict

WEIGHTS_SUM_TOLERANCE = 1e-6


class PriorityWeights(BaseModel):
    """Weights of the three signals in `performance_score`. They must add up to 1."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    hit: float = Field(default=0.6, ge=0, allow_inf_nan=False)
    interaction: float = Field(default=0.25, ge=0, allow_inf_nan=False)
    consistency: float = Field(default=0.15, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _weights_add_up_to_one(self) -> Self:
        if abs(self.hit + self.interaction + self.consistency - 1) > WEIGHTS_SUM_TOLERANCE:
            raise ValueError("priority weights must add up to 1")
        return self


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
    # Timezone (IANA name) whose midnight starts "today" in the radar summary.
    timezone: str = "UTC"
    # Priority score (docs/domain/calculations.md). The weights are a JSON object, for example
    # '{"hit": 0.5, "interaction": 0.3, "consistency": 0.2}', and must add up to 1.
    priority_weights: PriorityWeights = PriorityWeights()
    # A ratio at or above the cap gives the maximum signal. Both must be greater than 1.
    # None of the float settings accepts `inf` or `nan`.
    priority_hit_cap: float = Field(default=10.0, gt=1, allow_inf_nan=False)
    priority_interaction_cap: float = Field(default=3.0, gt=1, allow_inf_nan=False)
    priority_half_life_days: float = Field(default=7.0, gt=0, allow_inf_nan=False)
    # Number of earlier items of the account used as the baseline, and the fewest that make
    # a baseline usable (it cannot exceed the size).
    priority_baseline_size: int = Field(default=20, ge=1)
    priority_min_baseline: int = Field(default=5, ge=1)
    # An item with `outlier_ratio` at or above this counts as a hit for the account's consistency.
    priority_hit_threshold: float = Field(default=3.0, gt=0, allow_inf_nan=False)

    # AI judgment of the radar items. The file with the prompt and the pillars lives outside the
    # repo (see config/judgment.example.json). Unset or empty, the judgment job ends in error and
    # the rest of the app runs.
    judgment_config_path: Path | None = None
    anthropic_api_key: SecretStr | None = None
    judgment_model: str = "claude-sonnet-5-5"
    # Most items the judgment job sends to the model per run. It runs once a day.
    judgment_daily_cap: int = Field(default=100, ge=1)

    @field_validator("timezone")
    @classmethod
    def _timezone_is_known(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ValueError, OSError, LookupError):
            raise ValueError("timezone must be an IANA timezone name") from None
        return value

    @model_validator(mode="after")
    def _baseline_can_reach_its_minimum(self) -> Self:
        # Otherwise no baseline would ever be usable and two signals would always be null.
        if self.priority_min_baseline > self.priority_baseline_size:
            raise ValueError("priority_min_baseline must not exceed priority_baseline_size")
        return self
