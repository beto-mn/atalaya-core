import logging
from importlib.metadata import version
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import select

from atalaya_core.db import SessionDep

PACKAGE_NAME = "atalaya-core"
DATABASE_UNAVAILABLE = "database_unavailable"

logger = logging.getLogger(__name__)

router = APIRouter()


class Health(BaseModel):
    status: Literal["ok"]
    version: str
    database: Literal["ok", "unavailable"]


@router.get("/api/health")
def get_health(session: SessionDep) -> Health:
    database: Literal["ok", "unavailable"] = "ok"
    try:
        session.exec(select(1)).one()
    except SQLAlchemyError:
        # BR-SEC-006: log only the code, never the path or the driver message.
        logger.error("health_check_failed error_code=%s", DATABASE_UNAVAILABLE)
        database = "unavailable"
    return Health(status="ok", version=version(PACKAGE_NAME), database=database)
