from sqlalchemy import Engine

from atalaya_core.config import Settings
from atalaya_core.jobs.scheduler import Job


def registered_jobs(settings: Settings, engine: Engine) -> list[Job]:
    """Every job the scheduler runs. A module adds its jobs here and nowhere else."""
    return []
