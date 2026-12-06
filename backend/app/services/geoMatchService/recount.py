"""Пересчёт geo_match без полного прогона видео.

Нужен интерфейсу: пользователь меняет индекс OSM или просто хочет
повторить сопоставление, не запуская анализ заново. Стадия читает
уже готовые stages (visual_analysis, place_profile, map_localization)
и не трогает видео.
"""

from __future__ import annotations

from uuid import uuid4

from app import config
from app.core.jobs import load_job, mutate_job
from app.services.geoMatchService.stage import extract_geo_match
from app.storage import StorageService
from app.utils.errors import JobNotFound


class GeoMatchBusy(RuntimeError):
    """Пересчёт невозможен: задание выполняется или на паузе."""


def current_state(job_id: str) -> dict:
    """Последний результат стадии без пересчёта."""

    job = load_job(job_id)
    state = (job.get("stages") or {}).get("geo_match") or {}

    return {
        "status": state.get("status") or "pending",
        "error": state.get("error"),
        "note": state.get("note"),
        "result": state.get("result") or {},
        "observations": state.get("observations") or [],
    }


def recompute(job_id: str) -> dict:
    """Пересчитать сопоставление по готовым этапам."""

    if not getattr(config, "GEO_MATCH_ENABLED", True):
        raise GeoMatchBusy(
            "Геометрический канал отключён (GEO_MATCH_ENABLED=false)."
        )

    job = load_job(job_id)

    if job.get("status") in ("queued", "running"):
        raise GeoMatchBusy("Задание выполняется: дождитесь завершения.")

    stages = job.get("stages") or {}

    if (stages.get("visual_analysis") or {}).get("status") != "completed":
        raise JobNotFound(
            "Визуальный анализ не завершён: BEV-скетч строить не из чего."
        )

    run_id = uuid4().hex
    storage = StorageService.for_run(job_id, run_id)
    storage.ensure_dirs()

    try:
        result = extract_geo_match(
            storage,
            stages,
            job.get("options") or {},
            progress=None,
        )

    except Exception as error:
        def _fail(current: dict) -> None:
            _state(current).update(
                status="failed",
                error=str(error)[:4000],
                note="Пересчёт не выполнен: " + str(error)[:400],
            )

        mutate_job(job_id, _fail)
        raise

    def _complete(current: dict) -> None:
        state = _state(current)

        if state.get("run_id"):
            state.setdefault("history", []).append({
                "run_id": state["run_id"],
                "result": state.get("result"),
            })

        state.update(
            status="completed",
            run_id=run_id,
            result_run_id=run_id,
            result=result,
            observations=result.get("observations") or [],
            note=result.get("note"),
            error=None,
            progress=100.0,
            progress_message=None,
        )

    mutate_job(job_id, _complete)

    return result


def _state(job: dict) -> dict:
    return job.setdefault("stages", {}).setdefault("geo_match", {
        "status": "pending",
        "run_id": None,
        "result_run_id": None,
        "result": {},
        "observations": [],
        "history": [],
        "error": None,
        "note": None,
        "progress": 0.0,
        "progress_message": None,
    })


__all__ = ["GeoMatchBusy", "current_state", "recompute"]
