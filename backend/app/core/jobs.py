"""Хранение заданий.

Каждое задание лежит в backend/data/<id>/job.json. Здесь собраны
чтение и атомарная запись JSON, общая блокировка, обновление
прогресса и проверка, включён ли этап в настройках задания.

Раскладка файлов задания и все прочие файловые операции —
в app/services/storage.py (StorageService). Этот модуль владеет
только job.json, блокировкой и прогрессом.
"""

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock

from app.config import DATA_DIR, STAGE_WEIGHTS
from app.core.parameters import BY_STAGE
from app.storage import StorageService
from app.utils.errors import JobError, JobNotFound


DATA = DATA_DIR
DATA.mkdir(parents=True, exist_ok=True)

LOCK = RLock()

PROGRESS_UPDATE_INTERVAL = 0.5

LAST_PROGRESS_UPDATE = {}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _storage(job_id: str) -> StorageService:
    """Нормализует job_id (UUID-валидация) и отдаёт сервис задания.

    Невалидный id → JobNotFound (API отдаёт 404).
    """
    try:
        return StorageService.for_job(job_id)
    except ValueError:
        raise JobNotFound("Задание не найдено.") from None


def job_folder(job_id: str) -> Path:
    return _storage(job_id).folder


def load_job(job_id: str) -> dict:
    with LOCK:
        path = _storage(job_id).job_json

        if not path.is_file():
            raise JobNotFound("Задание не найдено.")

        with path.open(
            "r",
            encoding="utf-8",
        ) as file:
            return json.load(file)


def save_job(job: dict) -> None:
    storage = _storage(job["id"])
    folder = storage.folder
    folder.mkdir(parents=True, exist_ok=True)

    target = storage.job_json
    temporary = folder / (
        f"job.{os.getpid()}.{time.monotonic_ns()}.tmp"
    )

    payload = json.dumps(
        job,
        ensure_ascii=False,
        indent=2,
    )

    last_error = None

    for attempt in range(6):
        try:
            with temporary.open(
                "w",
                encoding="utf-8",
            ) as file:
                file.write(payload)
                file.flush()

                os.fsync(file.fileno())

            os.replace(temporary, target)

            return

        except PermissionError as error:
            last_error = error

            time.sleep(0.25 * (attempt + 1))

        except OSError as error:
            last_error = error

            time.sleep(0.25 * (attempt + 1))

    try:
        temporary.unlink(missing_ok=True)

    except OSError:
        pass

    raise JobError(
        "Не удалось сохранить состояние задания. "
        "Файл job.json может быть занят другим процессом. "
        f"Подробности: {last_error}"
    )


def mutate_job(job_id: str, callback) -> dict:
    with LOCK:
        job = load_job(job_id)

        callback(job)

        job["updated_at"] = now()

        save_job(job)

        return job


def set_progress(
    job_id: str,
    message: str,
) -> None:
    mutate_job(
        job_id,
        lambda job: job.update(
            progress=message,
        ),
    )


def set_stage_progress(
    job_id: str,
    stage: str,
    stage_percent: float,
    message: str | None = None,
) -> None:
    stage_percent = max(
        0.0,
        min(100.0, float(stage_percent)),
    )

    current_time = time.monotonic()

    progress_key = (job_id, stage)

    last_time = LAST_PROGRESS_UPDATE.get(
        progress_key,
        0.0,
    )

    is_final = stage_percent >= 100.0
    early_phase = stage_percent <= 10.0

    if (
        not is_final
        and not early_phase
        and current_time - last_time
        < PROGRESS_UPDATE_INTERVAL
    ):
        return

    LAST_PROGRESS_UPDATE[progress_key] = current_time

    def update(job):
        job.setdefault("stage_progress", {})

        for name in STAGE_WEIGHTS:
            job["stage_progress"].setdefault(
                name,
                0.0,
            )

        job["stage_progress"][stage] = stage_percent

        state = job.get("stages", {}).get(stage)

        if state is not None:
            state["progress"] = stage_percent

            if message:
                state["progress_message"] = message

        total = sum(
            STAGE_WEIGHTS.get(name, 0.0) * percent / 100
            for name, percent
            in job["stage_progress"].items()
        )

        job["progress_percent"] = round(
            total,
            1,
        )

        if message:
            job["progress"] = message

        else:
            job["progress"] = (
                f"{stage}: {stage_percent:.0f}%"
            )

    mutate_job(job_id, update)


def stage_enabled(
    stage: str,
    options: dict,
) -> bool:
    """Включён ли этап в настройках задания.

    Консолидированные этапы читают новый ключ, а для старых job.json
    откатываются на прежние флаги: visual_analysis объединяет
    scene_objects, visual_profile и faces, place_profile — road_geometry
    и landmarks, location_prompt — ai_prompt.
    """

    if stage == "visual_analysis":
        if "visual_analysis" in options:
            return bool(options["visual_analysis"])
        return any(
            bool(options.get(name, True))
            for name in ("scene_objects", "visual_profile", "faces")
        )

    if stage == "place_profile":
        if "place_profile" in options:
            return bool(options["place_profile"])
        return any(
            bool(options.get(name, True))
            for name in ("road_geometry", "landmarks")
        )

    if stage == "location_prompt":
        if "location_prompt" in options:
            return bool(options["location_prompt"])
        return bool(options.get("ai_prompt", True))

    parameter = BY_STAGE.get(stage)

    if parameter is None:
        return True

    return bool(
        options.get(
            parameter.id,
            parameter.default,
        )
    )