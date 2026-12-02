"""Выбор кадров для анализа.

Считает равномерные моменты времени, добавляет середины найденных
сцен и убирает слишком близкие дубли. Один и тот же набор кадров
используют визуальный анализ и геометрия дороги; визуальный анализ
дополнительно переиспользуется профилем места по artifact.
"""

from pathlib import Path

from app.config import (
    DEFAULT_ANALYSIS_FRAMES,
    MAX_ANALYSIS_FRAMES,
    MIN_FRAME_SPACING_SECONDS,
)
from app.services.mediaService.ffmpeg import extract_frame
from app.storage import StorageService
from app.utils.paths import relative


def analysis_frame_count(options: dict) -> int:
    """Сколько кадров разрешено бюджетом (потолок, а не цель)."""

    value = options.get("max_frames")

    if value is None:
        # Алиас нового имени: старые клиенты продолжают работать.
        value = options.get(
            "max_frames_budget",
            DEFAULT_ANALYSIS_FRAMES,
        )

    try:
        value = int(value)

    except (TypeError, ValueError):
        value = DEFAULT_ANALYSIS_FRAMES

    return max(1, min(MAX_ANALYSIS_FRAMES, value))


def frames_from_selection(
    result: dict | None,
    storage: StorageService,
) -> list[dict]:
    """Кадры из результата подэтапа автоотбора."""

    result = result if isinstance(result, dict) else {}

    if result.get("enabled") is False:
        return []

    frames = []

    for item in result.get("frames") or []:
        if not isinstance(item, dict):
            continue

        artifact = item.get("artifact")

        if not artifact:
            continue

        path = storage.resolve(artifact)

        if not path.is_file():
            continue

        frames.append({
            "timestamp": float(item.get("timestamp") or 0.0),
            "artifact": artifact,
            "path": path,
            "score": item.get("score"),
            "cluster": item.get("cluster"),
        })

    return frames


def selection_frames(
    stages: dict,
    storage: StorageService,
) -> list[dict]:
    """Отобранные кадры из завершённого visual_analysis.

    Автоотбор — первый подэтап visual_analysis, поэтому потребители
    (place_profile) берут его результат из той же стадии, не декодируя
    видео повторно. Старое имя ``frame_selection`` поддерживается для
    заданий, созданных до слияния стадий.
    """

    visual = (stages or {}).get("visual_analysis") or {}

    if visual.get("status") == "completed":
        result = visual.get("result") or {}
        frames = frames_from_selection(
            result.get("frame_selection"),
            storage,
        )

        if frames:
            return frames

    legacy = (stages or {}).get("frame_selection") or {}

    if legacy.get("status") != "completed":
        return []

    return frames_from_selection(legacy.get("result"), storage)


def select_timestamps(
    duration: float,
    count: int,
    stages: dict,
) -> list[float]:
    count = max(1, int(count))

    if duration <= 0:
        return []

    # Для короткого клипа не имеет смысла брать тысячи почти
    # одинаковых кадров: держим минимальный шаг между ними.
    uniform_count = min(
        count,
        max(
            1,
            int(duration / MIN_FRAME_SPACING_SECONDS) + 1,
        ),
    )

    times = [
        duration * (index + 0.5) / uniform_count
        for index in range(uniform_count)
    ]

    times.extend(_scene_centers(stages))

    times = sorted({
        round(min(max(0.0, value), duration * 0.999), 6)
        for value in times
    })

    return _thin(_limit_timestamps(times, count))


def _scene_centers(stages: dict) -> list[float]:
    stage = stages.get("scenes", {})

    if stage.get("status") != "completed":
        return []

    intervals = stage.get("result", {}).get(
        "intervals",
        [],
    )

    centers = []

    for value in intervals:
        if not isinstance(value, (list, tuple)):
            continue

        if len(value) < 2:
            continue

        centers.append(
            (float(value[0]) + float(value[1])) / 2
        )

    return centers


def _limit_timestamps(
    times: list[float],
    count: int,
) -> list[float]:
    if len(times) <= count:
        return times

    return [
        times[
            min(
                len(times) - 1,
                int((index + 0.5) * len(times) / count),
            )
        ]
        for index in range(count)
    ]


def _thin(times: list[float]) -> list[float]:
    """Убирает кадры, которые стоят почти вплотную."""
    result = []

    for value in times:
        if (
            result
            and value - result[-1] < MIN_FRAME_SPACING_SECONDS
        ):
            continue

        result.append(value)

    return result


def stage_frames(
    folder: Path,
    run_folder: Path,
    video: Path,
    duration: float,
    stages: dict,
    count: int,
    prefix: str = "frame",
) -> list[dict]:
    """Извлечь кадры стадии."""

    saved = []

    for index, timestamp in enumerate(
        select_timestamps(duration, count, stages)
    ):
        destination = run_folder / (
            f"{prefix}_{index:03d}.jpg"
        )

        extract_frame(video, destination, timestamp)

        saved.append({
            "timestamp": timestamp,
            "artifact": relative(folder, destination),
            "path": destination,
        })

    return saved
