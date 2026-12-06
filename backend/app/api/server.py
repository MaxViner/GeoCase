"""Точка входа FastAPI.

Здесь только создание приложения, lifespan и подключение роутеров.
Бизнес-логика и endpoints разнесены по отдельным модулям.
"""


import logging

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


from app.core.executor import PAUSED_JOBS, POOL
from app.core.jobs import (
    DATA,
    load_job,
    save_job,
)
from app.api.endpoints import (
    ai_router,
    artifact_router,
    geo_match_router,
    geo_research_router,
    ghost_map_router,
    health_router,
    job_router,
    koda_flow_router,
    location_prompt_router,
    map_search_router,
    observation_router,
    odometry_lab_router,
    option_router,
    report_router,
    dev_services_router,
    video_lab_router,
)
from app.api.test_endpoints import (
    geo_clue_router,
    test_router,
)
from app.utils.errors import (
    JobConflict,
    JobNotFound,
    JobRejected,
)


logger = logging.getLogger(__name__)



@asynccontextmanager
async def lifespan(appServer):
    logger.warning("BACKEND STARTED")

    _recover_interrupted_jobs()

    yield

    logger.warning(
        "BACKEND SHUTDOWN REQUESTED: "
        "waiting for active pipeline task"
    )

    POOL.shutdown(
        wait=True,
        cancel_futures=True,
    )

    logger.warning("BACKEND SHUTDOWN COMPLETE")



def _recover_interrupted_jobs() -> None:
    """Пометить незавершённые задания после перезапуска backend."""


    for path in DATA.glob("*/job.json"):
        job = load_job(path.parent.name)

        # Пауза переживает перезапуск backend: не превращаем её
        # в «прерванный запуск» и не требуем повторного этапа.
        if (
            job.get("status") == "paused"
            or job.get("pause_requested")
        ):
            PAUSED_JOBS.add(path.parent.name)
            job["status"] = "paused"
            job["progress"] = "Пауза"

            for stage in job.get("stages", {}).values():
                if stage.get("status") == "running":
                    stage["status"] = "paused"
                    stage["progress_message"] = "Пауза"

            save_job(job)
            continue

        if job.get("status") not in (
            "queued",
            "running",
        ):
            continue

        job["status"] = "partial"
        job["progress"] = (
            "Прошлый запуск был прерван. "
            "Повторите нужный этап."
        )

        for stage in job.get("stages", {}).values():
            if stage.get("status") in (
                "pending",
                "running",
            ):
                stage["status"] = "failed"
                stage["error"] = "Запуск прерван."

        save_job(job)



appServer = FastAPI(
    title="Local Video Evidence",
    lifespan=lifespan,
)


def _error_response(status_code: int, error: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"detail": str(error)},
    )


@appServer.exception_handler(JobNotFound)
async def _job_not_found(request: Request, error: JobNotFound):
    return _error_response(404, error)


@appServer.exception_handler(JobRejected)
async def _job_rejected(request: Request, error: JobRejected):
    return _error_response(400, error)


@appServer.exception_handler(JobConflict)
async def _job_conflict(request: Request, error: JobConflict):
    return _error_response(409, error)


appServer.include_router(health_router)
appServer.include_router(job_router)
appServer.include_router(option_router)
appServer.include_router(artifact_router)
appServer.include_router(observation_router)
appServer.include_router(report_router)
appServer.include_router(koda_flow_router)
appServer.include_router(location_prompt_router)
appServer.include_router(ai_router)
appServer.include_router(geo_research_router)
appServer.include_router(map_search_router)
appServer.include_router(ghost_map_router)

# Тестовые роутеры подключены всегда, но сами отдают 404, пока
# ENABLE_TEST_ENDPOINTS не равен 1. Так контракт скрыт, а тесты
# могут проверить поведение.
appServer.include_router(test_router)
appServer.include_router(geo_clue_router)
appServer.include_router(video_lab_router)
appServer.include_router(odometry_lab_router)
appServer.include_router(dev_services_router)