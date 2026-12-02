"""Порядок этапов анализа.

Здесь перечислены все этапы и описано, какой анализатор вызывать
для каждого из них. executor передаёт сюда задание, а pipeline
запускает нужную функцию с подготовленными аргументами.

Визуальные этапы консолидированы: visual_analysis объединяет
метрики, гео-улики, OCR, семантику и лица, place_profile — дорогу,
геометрию, ориентиры, одометрию и BEV. location_prompt завершает
цепочку.

Все файловые операции этапов идут через StorageService — единую
точку, которая знает раскладку папок задания. Этапы, которым файлы
не нужны (например, scenes — он работает с video как с Path),
получают только Path-аргументы.
"""

from pathlib import Path
from typing import Callable

from app.services.aiService.stage import extract_location_prompt
from app.services.audioService.audio_structure import extract_audio_structure
from app.services.audioService.speech import extract_speech
from app.services.geoInspectService.location import extract_location_evidence
from app.core.map_area.stage import extract_map_area
from app.services.mapLocalizationService.stage import (
    extract_map_localization,
)
from app.services.mediaService.metadata import extract_metadata
from app.services.placeProfileService.stage import extract_place_profile
from app.services.preprocessingService.prepare import prepare
from app.services.summarizationService.context import extract_structure
from app.services.summarizationService.summary import extract_summary
from app.services.summarizationService.video_structure import extract_video_structure
from app.services.visualAnalysisService.stage import extract_visual_analysis
from app.services.visualInspectorService.scenes import extract_scenes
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

    if stage == "prepare":
        return prepare(storage, progress)

    prepared = stages["prepare"]["result"]
    video = storage.resolve(prepared["preview"])

    handlers = {
        "metadata": lambda: extract_metadata(
            storage,
        ),

        "scenes": lambda: extract_scenes(
            video,
            prepared["duration"],
            progress,
        ),

        "speech": lambda: extract_speech(
            storage,
            video,
            prepared,
            options,
            progress,
        ),

        "audio_structure": lambda: extract_audio_structure(
            storage,
            video,
            prepared,
            progress,
            options,
        ),

        "structure": lambda: extract_structure(
            storage,
            stages,
            progress,
        ),

        "visual_analysis": lambda: extract_visual_analysis(
            storage,
            video,
            prepared["duration"],
            stages,
            options,
            progress,
        ),

        "place_profile": lambda: extract_place_profile(
            storage,
            video,
            prepared["duration"],
            stages,
            options,
            progress,
        ),

        "location_evidence": lambda: extract_location_evidence(
            storage,
            stages,
            progress,
        ),

        "summary": lambda: extract_summary(
            storage,
            stages,
            progress,
        ),

        "video_structure": lambda: extract_video_structure(
            storage,
            stages,
            progress,
        ),

        "location_prompt": lambda: extract_location_prompt(
            storage,
            stages,
            progress,
        ),

        # Завершающая стадия: поля ввода + ручные правки -> карта.
        "map_localization": lambda: extract_map_localization(
            storage,
            stages,
            options,
            progress,
            overrides=stage_overrides,
        ),

        # Финальный слой карты: только презентация готового результата.
        "map_area": lambda: extract_map_area(
            storage,
            stages,
            options,
            progress,
        ),
    }

    if stage not in handlers:
        raise ValueError(f"Неизвестный этап: {stage}")

    return handlers[stage]()
