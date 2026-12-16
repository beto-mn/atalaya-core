from importlib.metadata import version
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

PACKAGE_NAME = "atalaya-core"

router = APIRouter()


class Health(BaseModel):
    status: Literal["ok"]
    version: str


@router.get("/api/health")
def get_health() -> Health:
    return Health(status="ok", version=version(PACKAGE_NAME))
