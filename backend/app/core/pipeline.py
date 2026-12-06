"""Порядок этапов анализа.

Здесь перечислены все этапы и описано, какой анализатор вызывать
для каждого из них. executor передаёт сюда задание, а pipeline
запускает нужную функцию с подготовленными аргументами.

Все файловые операции этапов идут через StorageService — единую
точку, которая знает раскладку папок задания. Этапы, которым файлы
не нужны (например, scenes — он работает с video как с Path),
получают только Path-аргументы.

Запуск этапов делегируется ServiceHub — единой оболочке сервисов.
"""

from pathlib import Path
from typing import Callable

from app.services.serviceHub import HUB
from app.storage import StorageService

STAGES = (
    "prepare",
    "metadata",
    "scenes",
    "speech",
    "audio_structure",
    "structure",
    "visual_analysis",
    "place_profile",
    "location_evidence",
    "summary",
    "video_structure",
    "location_prompt",
    "map_localization",
    "map_area",
    "geo_match",
)

# Карта зависимостей рядом с порядком стадий. REQUIRES — без чего
# этап не имеет смысла и должен быть помечен skipped; OPTIONAL —
# источники, отсутствие которых допустимо, но обязано попасть в note.
REQUIRES: dict[str, tuple[str, ...]] = {
    "prepare": (),
    "metadata": ("prepare",),
    "scenes": ("prepare",),
    "speech": ("prepare",),
    "audio_structure": ("prepare",),
    "structure": ("visual_analysis",),
    "visual_analysis": ("prepare",),
    "place_profile": ("prepare",),
    "location_evidence": ("prepare",),
    "summary": ("prepare",),
    "video_structure": ("prepare",),
    # Сводный промпт для внешней LLM — только по завершённым этапам,
    # поэтому зависит от location_evidence, но не от summary.
    "location_prompt": ("prepare", "location_evidence"),
    # Карта — предпоследняя стадия: ей нужны только уже собранные улики,
    # а какие именно этапы в них участвовали — дело добровольное.
    "map_localization": ("prepare",),
    # Финальный презентационный слой строится поверх готовой карты.
    "map_area": ("map_localization",),
    # Геометрический канал: без кадров визуального анализа скетч не построить.
    "geo_match": ("prepare", "visual_analysis"),
}

OPTIONAL: dict[str, tuple[str, ...]] = {
    "prepare": (),
    "metadata": (),
    "scenes": (),
    "speech": (),
    "audio_structure": (),
    "structure": (),
    "visual_analysis": ("scenes",),
    "place_profile": ("scenes", "visual_analysis"),
    "location_evidence": (
        "metadata",
        "speech",
        "audio_structure",
        "visual_analysis",
        "place_profile",
        "structure",
    ),
    "summary": ("speech", "visual_analysis"),
    "video_structure": ("scenes", "speech", "visual_analysis"),
    "location_prompt": (
        "summary",
        "place_profile",
        "visual_analysis",
    ),
    # Карта принимает всё, что улучшает поля ввода: пропажа любого
    # источника обязана попасть в note, а не остаться молчаливой пустотой.
    "map_localization": (
        "metadata",
        "speech",
        "audio_structure",
        "visual_analysis",
        "place_profile",
        "location_evidence",
        "summary",
    ),
    "map_area": ("location_evidence",),
    # Геометрия деградирует честно: без траектории, карты или масок
    # стадия сообщает причину, а не выдаёт пустой результат.
    "geo_match": (
        "place_profile",
        "map_localization",
        "metadata",
    ),
}


def blocked_by(stages: dict, stage: str) -> str | None:
    """Причина, по которой этап нельзя запускать на пустых данных."""

    for dependency in REQUIRES.get(stage, ()):
        state = (stages or {}).get(dependency) or {}
        status = state.get("status")

        if status == "completed":
            continue

        return (
            f"зависит от {dependency} "
            f"({status or 'нет данных'})"
        )

    return None


def unavailable_optional(stages: dict, stage: str) -> list[str]:
    """Необязательные источники, которые упали или были пропущены."""

    return [
        dependency
        for dependency in OPTIONAL.get(stage, ())
        if ((stages or {}).get(dependency) or {}).get("status")
        in ("failed", "skipped")
    ]


def run_stage(
    stage: str,
    folder: Path,
    run_id: str,
    options: dict,
    stages: dict,
    progress: Callable[[float, str], None],
    stage_overrides: dict | None = None,
) -> dict:
    storage = StorageService(folder=folder, run_id=run_id)
    storage.ensure_dirs()

    # prepare — нет подготовленного видео, вызываем напрямую
    if stage == "prepare":
        from app.services.preprocessingService.prepare import prepare
        return prepare(storage, progress)

    prepared = stages["prepare"]["result"]
    video = storage.resolve(prepared["preview"])

    kwargs: dict = {
        "prepared": prepared,
        "duration": prepared.get("duration", 0.0),
    }
    if stage_overrides:
        kwargs["overrides"] = stage_overrides

    return HUB.run_stage(
        stage,
        storage,
        stages,
        options,
        progress,
        video,
        **kwargs,
    )
