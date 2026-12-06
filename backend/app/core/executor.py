"""Очередь выполнения заданий.

Все этапы выполняются в одном фоновом потоке. Для каждого этапа
executor запускает анализатор, сохраняет результат и наблюдения,
ведёт историю прошлых попыток и выставляет итоговый статус задания.
"""

from concurrent.futures import ThreadPoolExecutor
from threading import RLock
from uuid import uuid4

from app.config import EARLY_EXIT_KEEP_STAGES
from app.core.early_exit import decide as funnel_decision
from app.core.early_exit import mark_closed as mark_funnel_closed
from app.core.early_exit import skip_note as funnel_skip_note
from app.core.jobs import (
    DATA,
    LAST_PROGRESS_UPDATE,
    LOCK,
    job_folder,
    load_job,
    mutate_job,
    save_job,
    set_progress,
    set_stage_progress,
    stage_enabled,
)
from app.core.pipeline import (
    STAGES,
    blocked_by,
    run_stage,
    unavailable_optional,
)
from app.core.engine.sycState import update_job_slice
from app.utils.errors import (
    JobConflict,
    JobNotFound,
    JobRejected,
    PauseRequested,
    SkipStage,
)

POOL = ThreadPoolExecutor(
    max_workers=1,
    thread_name_prefix="video-analysis",
)

# Задания, для которых пользователь запросил паузу. Множество
# проверяется в progress-callback, чтобы длинный этап остановился
# на ближайшем обновлении прогресса.
PAUSED_JOBS: set[str] = set()


# Сколько прошлых прогонов этапа хранить в job.json. История нужна
# для диагностики, но не должна разрастаться на каждый повтор.
HISTORY_LIMIT = 2


def is_paused(job_id: str) -> bool:
    return job_id in PAUSED_JOBS


def _ordered(selected: list[str]) -> list[str]:
    """Нормализовать выбор пользователя по порядку STAGES."""

    wanted = set(selected or ())
    return [stage for stage in STAGES if stage in wanted]


def execute(job_id: str, selected: list[str]) -> None:
    try:
        if is_paused(job_id):
            _mark_paused(job_id)
            return

        mutate_job(job_id, lambda job: job.update(status="running"))

        closure = None

        for stage in _ordered(selected):
            if is_paused(job_id):
                _mark_paused(job_id)
                return

            # ТЗ 1.2.4: остановленные стадии честно помечаются
            # «skipped» с причиной, а не остаются молча пустыми.
            if (
                closure is not None
                and stage not in EARLY_EXIT_KEEP_STAGES
            ):
                _mark_stage(job_id, stage, {
                    "status": "skipped",
                    "note": funnel_skip_note(closure),
                    "error": None,
                })
                continue

            _run_selected_stage(job_id, stage)

            if is_paused(job_id):
                _mark_paused(job_id)
                return

            if closure is None:
                closure = _maybe_close_funnel(job_id, stage)

        _finish_job(job_id)

    except PauseRequested:
        _mark_paused(job_id)

    except Exception as error:
        try:
            mutate_job(
                job_id,
                lambda job: job.update(
                    status="failed",
                    progress=f"Ошибка задания: {str(error)[:1000]}",
                ),
            )
        except Exception:
            pass


def _maybe_close_funnel(job_id: str, stage: str) -> dict | None:
    """ТЗ 1.2.2: закрыть воронку после стадии, если все условия выполнены."""

    try:
        job = load_job(job_id)
        state = (job.get("stages") or {}).get(stage) or {}

        if state.get("status") != "completed":
            return None

        if job.get("funnel_closed"):
            return job.get("funnel_closed")

        decision = funnel_decision(job)

        if not decision.get("closed"):
            return None

        def _mark(current: dict) -> None:
            mark_funnel_closed(current, decision, stage)

        mutate_job(job_id, _mark)

        return {**decision, "stage": stage}

    except Exception:
        # Диагностика воронки не должна ронять обработку.
        return None


def _run_selected_stage(job_id: str, stage: str) -> None:
    snapshot = load_job(job_id)

    if not stage_enabled(stage, snapshot["options"]):
        _mark_stage(job_id, stage, {
            "status": "skipped",
            "error": None,
            "note": "Отключено в настройках задания.",
            
        })
        return

    blocked = blocked_by(snapshot["stages"], stage)

    if blocked:
        _mark_stage(job_id, stage, {
            "status": "skipped",
            "note": f"Пропущено: {blocked}.",
        })
        return

    run_id = uuid4().hex
    _begin_stage(job_id, stage, run_id)

    try:
        snapshot = load_job(job_id)

        result = run_stage(
            stage=stage,
            folder=job_folder(job_id),
            run_id=run_id,
            options=snapshot["options"],
            stages=snapshot["stages"],
            stage_overrides=snapshot.get("map_search_overrides") or None,
            progress=lambda percent, message: _report_progress(
                job_id,
                stage,
                percent,
                message,
            ),
        )

        missing = unavailable_optional(snapshot["stages"], stage)

        if missing:
            result["note"] = _join_notes(
                result.get("note"),
                "Недоступны источники: " + ", ".join(missing) + ".",
            )

        observations = result.pop("observations", [])
        _complete_stage(job_id, stage, result, observations, run_id)

    except PauseRequested:
        _mark_stage(job_id, stage, {
            "status": "paused",
            "note": "Пауза по запросу пользователя.",
            "error": None,
            "progress_message": "Пауза",
        })
        raise

    except SkipStage as error:
        _mark_stage(job_id, stage, {
            "status": "skipped",
            "note": str(error),
            "error": None,
        })

    except Exception as error:
        _mark_stage(job_id, stage, {
            "status": "failed",
            "error": str(error)[:4000],
        })


def _join_notes(first, second: str) -> str:
    first = str(first or "").strip()

    if not first:
        return second

    return f"{first} {second}"


def _ensure_stage(job: dict, stage: str) -> dict:
    """Создать состояние этапа в старом job.json при повторе."""
    return job["stages"].setdefault(stage, {
        "status": "pending",
        "run_id": None,
        "result_run_id": None,
        "result": {},
        "observations": [],
        "history": [],
        "error": None,
        "note": None,
    })


def _mark_stage(job_id: str, stage: str, patch: dict) -> None:
    def update(job):
        _ensure_stage(job, stage).update(patch)

    mutate_job(job_id, update)


def _begin_stage(job_id: str, stage: str, run_id: str) -> None:
    def begin(job):
        state = _ensure_stage(job, stage)

        if state["run_id"] is not None:
            state["history"].append({
                "run_id": state["run_id"],
                "result_run_id": state["result_run_id"],
                "result": state["result"],
                "observations": state["observations"],
            })
            del state["history"][:-HISTORY_LIMIT]

        state.update(
            status="running",
            run_id=run_id,
            error=None,
            note=None,
            progress=0.0,
            progress_message=None,
        )

        job.setdefault("stage_progress", {})[stage] = 0.0
        LAST_PROGRESS_UPDATE.pop((job_id, stage), None)

        job["progress"] = f"Этап: {stage}"

    mutate_job(job_id, begin)


def _complete_stage(
    job_id: str,
    stage: str,
    result: dict,
    observations: list,
    run_id: str,
) -> None:
    def complete(job):
        _ensure_stage(job, stage).update(
            status="completed",
            result_run_id=run_id,
            result=result,
            observations=observations,
            note=result.get("note"),
            error=None,
            progress=100.0,
            progress_message=None,
        )

        job.setdefault("stage_progress", {})
        job["stage_progress"][stage] = 100.0

        # Единый срез движка и полей карты после каждого чекпоинта.
        try:
            update_job_slice(job, stage)
        except Exception:
            # Срез — диагностика и синхронизация, а не условие успеха
            # стадии: сбой сбора не должен помечать этап failed.
            pass

    mutate_job(job_id, complete)

def _finish_job(job_id: str) -> None:
    def finish(job):
        states = job["stages"]

        if states["prepare"]["status"] != "completed":
            status = "failed"
        elif any(
            item["status"] == "failed" for item in states.values()
        ):
            status = "partial"
        else:
            status = "completed"
            
        job["progress_percent"] = 100.0
        job.update(
            status=status,
            progress="Обработка завершена",
        )
   
    
    mutate_job(job_id, finish)


def _report_progress(
    job_id: str,
    stage: str,
    percent: float,
    message: str | None,
) -> None:
    """Обновить прогресс или прервать этап по запросу паузы."""

    if is_paused(job_id):
        raise PauseRequested()

    set_stage_progress(
        job_id,
        stage,
        percent,
        message,
    )


def _mark_paused(job_id: str) -> None:
    """Зафиксировать паузу в job.json."""

    def update(job):
        job["status"] = "paused"
        job["progress"] = "Пауза"
        job["pause_requested"] = True

        for state in (job.get("stages") or {}).values():
            if state.get("status") == "running":
                state["status"] = "paused"
                state["progress_message"] = "Пауза"

    mutate_job(job_id, update)


def request_pause(job_id: str) -> dict:
    """Поставить задание на паузу.

    Для queued/created пауза применяется сразу. Для running —
    выставляется флаг, и этап останавливается на ближайшем
    обновлении прогресса.
    """

    with LOCK:
        job = load_job(job_id)
        status = job.get("status")

        if status in ("completed", "partial", "failed"):
            raise JobConflict("Задание уже завершено.")

        PAUSED_JOBS.add(job_id)

        def update(current):
            current["pause_requested"] = True

            if current.get("status") in ("queued", "created"):
                current["status"] = "paused"
                current["progress"] = "Пауза"

                for state in (current.get("stages") or {}).values():
                    if state.get("status") == "pending":
                        state["note"] = "Пауза"

            else:
                current["progress"] = (
                    "Пауза запрошена: завершаю текущий шаг"
                )

        mutate_job(job_id, update)

        return load_job(job_id)


def request_resume(job_id: str) -> dict:
    """Продолжить задание с первого незавершённого этапа."""

    with LOCK:
        job = load_job(job_id)

        if job.get("status") != "paused":
            raise JobConflict("Задание не стоит на паузе.")

        PAUSED_JOBS.discard(job_id)

        mutate_job(
            job_id,
            lambda current: current.update(
                pause_requested=False,
                progress="Возобновление",
            ),
        )

        remaining = _remaining_stages(job)

        if not remaining:
            _finish_job(job_id)
            return load_job(job_id)

        schedule(job_id, remaining)

        return load_job(job_id)


def _remaining_stages(job: dict) -> list[str]:
    """Этапы, начиная с первого незавершённого."""

    states = job.get("stages") or {}

    for index, stage in enumerate(STAGES):
        state = states.get(stage) or {}

        if state.get("status") not in ("completed", "skipped"):
            return list(STAGES[index:])

    return []


def schedule(job_id: str, selected: list[str]) -> None:
    selected = _ordered(selected)

    with LOCK:
        job = load_job(job_id)

        if job["status"] in ("queued", "running"):
            raise JobConflict("Задание уже выполняется.")

        job.update(
            status="queued",
            progress="В очереди",
        )

        for stage in selected:
            _ensure_stage(job, stage).update(
                status="pending",
                error=None,
                note=None,
            )

        save_job(job)

        try:
            POOL.submit(execute, job_id, selected)
        except Exception:
            job["status"] = "failed"
            job["progress"] = "Не удалось запустить обработку"
            save_job(job)
            raise


def retry_stage(job_id: str, stage: str) -> dict:
    """Перезапустить этап и зависящие от него стадии.

    Проверки состояния — часть core-логики, поэтому API-слой только
    вызывает эту функцию и переводит исключения в HTTP-коды.
    """

    if stage not in STAGES:
        raise JobNotFound("Этап не найден.")

    job = load_job(job_id)

    if not stage_enabled(stage, job["options"]):
        raise JobRejected(
            "Этап отключён. Создайте задание с другими настройками."
        )

    if (
        stage != "prepare"
        and job["stages"]["prepare"]["status"] != "completed"
    ):
        raise JobConflict("Сначала повторите подготовку видео.")

    stages = _stages_for_retry(stage)

    if "map_localization" in stages and "map_area" not in stages:
        stages.append("map_area")

    # Геометрический канал строится поверх кадров, траектории и карты:
    # пересчёт любого из этих источников делает старый скетч устаревшим.
    geo_sources = (
        "visual_analysis",
        "place_profile",
        "map_localization",
        "metadata",
    )

    if (
        "geo_match" not in stages
        and any(item in stages for item in geo_sources)
    ):
        stages.append("geo_match")

    schedule(job_id, stages)

    return {"status": "queued"}


def request_full_run(job_id: str) -> dict:
    """ТЗ 1.2.5: «проверить подозреваемого» — догнать пропущенные стадии.

    Ранний выход отключается для задания, недостающие этапы ставятся
    в очередь. Уже завершённые этапы не пересчитываются.
    """

    job = load_job(job_id)

    if job.get("status") in ("queued", "running"):
        raise JobConflict("Задание уже выполняется.")

    states = job.get("stages") or {}
    remaining = [
        stage for stage in STAGES
        if (states.get(stage) or {}).get("status") != "completed"
    ]

    def _enable(current: dict) -> None:
        options = current.setdefault("options", {})
        options["funnel_early_exit"] = False
        current["funnel_closed"] = None
        current["funnel_closed_stage"] = None
        current["report_shortened"] = False

    mutate_job(job_id, _enable)

    if not remaining:
        _finish_job(job_id)
        return {"status": "completed", "stages": []}

    schedule(job_id, remaining)

    return {"status": "queued", "stages": remaining}


def _stages_for_retry(stage: str) -> list[str]:
    # Карта — завершающая стадия: любой пересчёт улик тянет за собой
    # пересчёт области поиска, иначе пользователь увидит устаревшую карту.
    if stage == "prepare":
        return list(STAGES)

    if stage == "scenes":
        return [
            "scenes",
            "structure",
            "visual_analysis",
            "place_profile",
            "location_evidence",
            "map_localization",
        ]

    if stage == "structure":
        return ["structure", "location_evidence", "map_localization"]

    if stage == "visual_analysis":
        return [
            "visual_analysis",
            "place_profile",
            "location_evidence",
            "map_localization",
        ]

    if stage == "place_profile":
        return ["place_profile", "location_evidence", "map_localization"]

    if stage == "location_prompt":
        return [
            "location_evidence",
            "summary",
            "location_prompt",
            "map_localization",
        ]

    if stage == "speech":
        return ["speech", "location_evidence", "map_localization"]

    if stage == "audio_structure":
        return ["audio_structure", "location_evidence", "map_localization"]

    if stage == "metadata":
        return ["metadata", "location_evidence", "map_localization"]

    if stage == "summary":
        return ["summary", "map_localization"]

    if stage == "location_evidence":
        return ["location_evidence", "map_localization"]

    return [stage]
