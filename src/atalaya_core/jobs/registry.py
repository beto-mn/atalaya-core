from sqlalchemy import Engine

from atalaya_core.config import Settings
from atalaya_core.jobs.scheduler import Job
from atalaya_core.radar.judgment import JudgmentLookup, judgment_jobs
from atalaya_core.radar.recompute import priority_jobs
from atalaya_core.radar.rss import rss_jobs


def registered_jobs(settings: Settings, engine: Engine) -> list[Job]:
    """Every job the scheduler runs. A module adds its jobs here and nowhere else."""
    relevance = JudgmentLookup(engine)
    jobs: list[Job] = []
    jobs.extend(rss_jobs(settings, engine, relevance=relevance))
    jobs.extend(priority_jobs(settings, engine, relevance))
    jobs.extend(judgment_jobs(settings, engine))
    return jobs
