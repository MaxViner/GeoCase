"""Пересчёт привязки к карте по полям ввода из UI.

Тот же код, что и стадия пайплайна, но вызывается точечно: после
правки полей формы не нужно заново обрабатывать видео. Результат
пишется в стадию `map_localization` (с историей прошлых попыток),
ручные правки запоминаются в ``job["map_search_overrides"]`` и
учитываются при следующем пересчёте и при перезапуске стадии.

Правила:
- задание в очереди/выполнении/на паузе — пересчёт отклоняется;
- стадия `prepare` обязательна, `location_evidence` — желательна
  (без неё поля заполняются по тому, что есть);
- сбой не оставляет «мусорного» результата: стадия помечается failed
  с причиной.
"""

from __future__ import annotations

from uuid import uuid4

from app.config import MAP_SEARCH_ENABLED
from app.core.executor import is_paused
from app.core.jobs import load_job, mutate_job
from app.core.map_area.stage import extract_map_area
from app.services.mapLocalizationService.stage import (
    extract_map_localization,
)
from app.storage import StorageService
from app.utils.errors import JobNotFound


class MapSearchBusy(RuntimeError):
    """Пересчёт сейчас невозможен: задание занято или стадия выключена."""


def recompute(
    job_id: str,
    overrides: dict | None = None,
    use_network: bool | None = None,
) -> dict:
    """Пересчитать область/точку по полям и сохранить в задание."""

    if not MAP_SEARCH_ENABLED:
        raise MapSearchBusy(
            "Привязка к карте отключена (MAP_SEARCH_ENABLED=false)."
        )

    job = load_job(job_id)

    if job.get("status") in ("queued", "running"):
        raise MapSearchBusy("Задание выполняется: дождитесь завершения.")

    if is_paused(job_id):
        raise MapSearchBusy("Задание на паузе: возобновите обработку.")

    stages = job.get("stages") or {}
    prepare = (stages.get("prepare") or {}).get("status")

    if prepare != "completed":
        raise JobNotFound(
            "Подготовка видео не завершена: привязку построить нельзя."
        )

    merged = dict(job.get("map_search_overrides") or {})

    if overrides:
        merged.update(overrides)

    if use_network is not None:
        merged["use_network"] = bool(use_network)

    run_id = uuid4().hex
    storage = StorageService.for_run(job_id, run_id)
    storage.ensure_dirs()

    options = job.get("options") or {}

    try:
        result = extract_map_localization(
            storage,
            stages,
            options,
            progress=None,
            overrides=merged or None,
        )
    except Exception as error:
        def _fail(current: dict) -> None:
            _ensure_state(current, "map_localization").update(
                status="failed",
                error=str(error)[:4000],
                note="Пересчёт не выполнен: " + str(error)[:400],
            )

        mutate_job(job_id, _fail)
        raise

    def _complete(current: dict) -> None:
        state = _ensure_state(current, "map_localization")

        if state.get("run_id"):
            state["history"].append({
                "run_id": state["run_id"],
                "result_run_id": state.get("result_run_id"),
                "result": state.get("result"),
                "observations": state.get("observations"),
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

        current["map_search_overrides"] = merged

        # Ручные правки — это улики движка: обновляем досье тем же
        # результатом, иначе отчёт и карта показывают разные версии.
        engine = result.get("engine") or None

        if engine and "location_evidence" in (
            current.get("stages") or {}
        ):
            dossier = _ensure_state(
                current,
                "location_evidence",
            ).setdefault("result", {}).setdefault("dossier", {})
            dossier.update(
                hypotheses=engine.get("hypotheses") or [],
                summary=engine.get("summary") or dossier.get("summary"),
                confidence_label=(
                    engine.get("confidence_label")
                    or dossier.get("confidence_label")
                ),
                date_window=engine.get("date_window"),
                band=engine.get("band"),
                narrowing_note=engine.get("narrowing_note"),
                conflicts=engine.get("conflicts") or [],
                manual_evidence=engine.get("manual_evidence") or [],
            )

    mutate_job(job_id, _complete)
    _refresh_map_area(job_id, run_id)

    return {**result, "run_id": run_id}


def clear_overrides(job_id: str) -> dict:
    """Сбросить ручные правки полей и пересчитать от автозаполнения."""

    job = load_job(job_id)

    if job.get("status") in ("queued", "running"):
        raise MapSearchBusy("Задание выполняется: дождитесь завершения.")

    def _clear(current: dict) -> None:
        current["map_search_overrides"] = {}

    mutate_job(job_id, _clear)

    return recompute(job_id, overrides={}, use_network=None)


def current_state(job_id: str) -> dict:
    """Последний результат стадии (для GET без пересчёта)."""

    job = load_job(job_id)
    state = (job.get("stages") or {}).get("map_localization") or {}
    result = state.get("result") or {}

    if not result and state.get("status") != "failed":
        # Стадия ещё не запускалась: отдаём поля ввода по текущим этапам.
        result = preview_inputs(job)

    return {
        "status": state.get("status") or "pending",
        "error": state.get("error"),
        "result": result,
        "overrides": job.get("map_search_overrides") or {},
    }


def preview_inputs(job: dict) -> dict:
    """Поля ввода без пересчёта: форма готова до запуска стадии."""

    stages = job.get("stages") or {}
    job_id = job.get("id")

    storage = (
        StorageService.for_job(job_id)
        if job_id
        else None
    )
    merged = dict(job.get("map_search_overrides") or {})
    payload = collect_inputs_preview(stages, storage, merged)

    return {
        "resolution": "pending",
        "summary": (
            "Стадия ещё не выполнялась: проверьте заполненность полей "
            "и запустите пересчёт."
        ),
        "inputs": payload,
        "candidates": [],
        "bands": [],
        "geojson": {"type": "FeatureCollection", "features": []},
        "plan": [],
        "degradations": payload.get("notes") or [],
    }


def collect_inputs_preview(stages: dict, storage, overrides: dict) -> dict:
    """Обёртка над inputs.collect_inputs (импорт ленивый для тестов)."""

    from app.services.mapLocalizationService.inputs import collect_inputs

    return collect_inputs(stages, storage, overrides)


def _refresh_map_area(job_id: str, run_id: str) -> None:
    """Обновить финальный слой карты тем же ручным состоянием."""

    job = load_job(job_id)

    if "map_area" not in (job.get("stages") or {}):
        return

    storage = StorageService.for_run(job_id, run_id)
    storage.ensure_dirs()

    try:
        result = extract_map_area(
            storage,
            job.get("stages") or {},
            job.get("options") or {},
        )
    except Exception:
        # Презентационный слой не должен ломать пересчёт: старые
        # полосы и точки остаются, карта локализации уже обновлена.
        return

    observations = result.pop("observations", [])

    def _update(current: dict) -> None:
        state = _ensure_state(current, "map_area")

        if state.get("run_id"):
            state["history"].append({
                "run_id": state["run_id"],
                "result_run_id": state.get("result_run_id"),
                "result": state.get("result"),
                "observations": state.get("observations"),
            })

        state.update(
            status="completed",
            run_id=run_id,
            result_run_id=run_id,
            result=result,
            observations=observations,
            note=result.get("note"),
            error=None,
            progress=100.0,
            progress_message=None,
        )

    mutate_job(job_id, _update)


def _ensure_state(job: dict, stage: str) -> dict:
    return job.setdefault("stages", {}).setdefault(stage, {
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


__all__ = ["MapSearchBusy", "current_state", "preview_inputs", "recompute"]
