"""Срез движка и полей карты после каждого чекпоинта."""

from app.services.syncService.stage import (
    build_slice,
    funnel_progress,
    funnel_snapshot,
    update_job_slice,
)

__all__ = [
    "build_slice",
    "funnel_progress",
    "funnel_snapshot",
    "update_job_slice",
]
