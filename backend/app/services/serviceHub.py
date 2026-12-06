"""Единая оболочка сервисов анализа.

Сервисы сгруппированы по ролям в пайплайне:

  IngestionService  — подготовка видео и чтение метаданных
  SceneService      — поиск сцен и отбор кадров
  VisualService     — визуальный анализ, гео-улики, одометрия, BEV
  AudioService      — аудио, речь, семантические звуки
  WeakCluesService  — слабые улики: фенология, птицы, ландшафт
  EvidenceService   — агрегация улик, сводки, структура видео
  ResearchService   — исследование карты, промпты для AI
  MapService        — локализация на карте, область поиска

Каждый сервис имеет единый контракт:
  describe()  — паспорт сервиса для UI и диагностики
  status()    — доступность моделей и зависимостей
  run()       — выполнение этапа пайплайна

ServiceHub — единственная точка входа. Все вызовы идут ТОЛЬКО
через хаб. Тяжёлые зависимости импортируются лениво.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

ProgressFn = Callable[[float, str], None]


def _noop_progress(percent: float, message: str = "") -> None:
    return None


class StageService:
    """Базовый сервис одного ключевого этапа."""

    name = "stage"
    title = "Этап"
    stages: tuple[str, ...] = ()

    def describe(self) -> dict:
        return {
            "name": self.name,
            "title": self.title,
            "stages": list(self.stages),
            "status": self.status(),
        }

    def status(self) -> dict:
        return {"available": True}

    def run(
        self,
        stage_name: str,
        storage: Any,
        stages: dict,
        options: dict,
        progress: ProgressFn | None = None,
        video: Path | None = None,
        **kwargs: Any,
    ) -> dict:
        raise NotImplementedError


# ====================================================================
# A. Подготовка видео и метаданные
# ====================================================================

class IngestionService(StageService):
    """Подготовка видео к анализу и чтение метаданных.

    Этапы: prepare, metadata
    Пакеты: preprocessingService, mediaService
    """

    name = "ingestion"
    title = "Загрузка и метаданные"
    stages = ("prepare", "metadata")

    def status(self) -> dict:
        try:
            from app.utils.commands import require_tools
            require_tools("ffmpeg", "ffprobe")
            return {"available": True, "tools": ["ffmpeg", "ffprobe"]}
        except Exception as error:
            return {"available": False, "error": str(error)[:500]}

    def run(
        self,
        stage_name: str,
        storage: Any,
        stages: dict,
        options: dict,
        progress: ProgressFn | None = None,
        video: Path | None = None,
        **kwargs: Any,
    ) -> dict:
        if stage_name == "prepare":
            from app.services.preprocessingService.prepare import prepare
            return prepare(storage, progress or _noop_progress)

        if stage_name == "metadata":
            from app.services.mediaService.metadata import extract_metadata
            return extract_metadata(storage)

        raise ValueError(f"Неизвестный этап: {stage_name}")


# ====================================================================
# Б. Сцены и отбор кадров
# ====================================================================

class SceneService(StageService):
    """Поиск сцен и автоматический отбор кадров.

    Этапы: scenes, frame_selection
    Пакеты: visualInspectorService, frameSelectionService
    """

    name = "scenes"
    title = "Сцены и отбор кадров"
    stages = ("scenes", "frame_selection")

    def status(self) -> dict:
        try:
            import importlib.util
            return {
                "available": True,
                "scenedetect": (
                    importlib.util.find_spec("scenedetect") is not None
                ),
            }
        except Exception as error:
            return {"available": True, "error": str(error)[:500]}

    def run(
        self,
        stage_name: str,
        storage: Any,
        stages: dict,
        options: dict,
        progress: ProgressFn | None = None,
        video: Path | None = None,
        **kwargs: Any,
    ) -> dict:
        if stage_name == "scenes":
            from app.services.visualAnalysisService.scenes import extract_scenes
            duration = kwargs.get("duration", 0.0)
            return extract_scenes(video or Path("/dev/null"), duration, progress or _noop_progress)

        if stage_name == "frame_selection":
            from app.services.visualAnalysisService.frameSelection.stage import extract_frame_selection
            return extract_frame_selection(
                storage, video or Path("/dev/null"),
                kwargs.get("duration", 0.0),
                stages, options, progress or _noop_progress,
            )

        raise ValueError(f"Неизвестный этап: {stage_name}")


# ====================================================================
# В. Визуальный анализ
# ====================================================================

class VisualService(StageService):
    """Визуальный анализ: метрики, гео-улики, OCR, сегментация, лица,
    одометрия и BEV.

    Этапы: visual_analysis, place_profile
    Пакеты: visualAnalysisService, geoCluesService, placeProfileService,
            odometryService, bevService
    """

    name = "visual"
    title = "Визуальный анализ"
    stages = ("visual_analysis", "place_profile")

    def status(self) -> dict:
        try:
            from app.services.geoInspectorService.geoClues import status as clues_status
            clues = clues_status()
        except Exception as error:
            clues = {"error": str(error)[:500]}

        try:
            import importlib.util
            return {
                "available": True,
                "geo_clue_models": clues,
                "sam2": importlib.util.find_spec("segment_anything") is not None,
                "timm": importlib.util.find_spec("timm") is not None,
            }
        except Exception as error:
            return {"available": True, "error": str(error)[:500]}

    # ── одиночный кадр ──────────────────────────────────────

    def metrics(self, path: Path) -> dict:
        from app.services.visualAnalysisService.metrics import (
            analyze_frame,
            describe_metrics,
        )
        metrics = analyze_frame(Path(path))
        return {
            "metrics": metrics,
            "descriptors": describe_metrics(metrics),
        }

    def geo_clues(self, path: Path) -> dict:
        from app.services.geoInspectorService.geoClues import analyze_frame
        return analyze_frame(Path(path))

    def segments(self, path: Path) -> dict:
        from app.services.visualAnalysisService.segmentation import run_segformer
        return run_segformer(Path(path))

    def faces(self, path: Path) -> dict:
        from app.services.visualAnalysisService.faces import detect_faces
        return detect_faces(Path(path))

    # ── последовательность ──────────────────────────────────

    def odometry(
        self,
        frames: list[dict],
        visual_result: dict | None = None,
        stages: dict | None = None,
        road_summary: dict | None = None,
        progress: ProgressFn | None = None,
    ) -> dict:
        from app.services.placeProfileService.odometry import extract_odometry
        return extract_odometry(
            frames, visual_result or {},
            stages or {}, road_summary,
            progress or _noop_progress,
        )

    def bev(
        self,
        trajectory: dict,
        detections_per_frame: list[dict] | None = None,
        road_segments: list[dict] | None = None,
        camera_height_m: float = 1.2,
    ) -> dict | None:
        from app.services.placeProfileService.bev.projection import build_bev
        return build_bev(
            trajectory,
            detections_per_frame or [],
            road_segments or [],
            camera_height_m=camera_height_m,
        )

    def render_bev(self, bev: dict, output: Path) -> Path:
        from app.services.placeProfileService.bev.render import render_bev_png
        return render_bev_png(bev, Path(output))

    def run(
        self,
        stage_name: str,
        storage: Any,
        stages: dict,
        options: dict,
        progress: ProgressFn | None = None,
        video: Path | None = None,
        **kwargs: Any,
    ) -> dict:
        if stage_name == "visual_analysis":
            from app.services.visualAnalysisService.stage import extract_visual_analysis
            duration = kwargs.get("duration", 0.0)
            return extract_visual_analysis(
                storage, video or Path("/dev/null"),
                duration, stages, options, progress or _noop_progress,
            )

        if stage_name == "place_profile":
            from app.services.placeProfileService.stage import extract_place_profile
            duration = kwargs.get("duration", 0.0)
            return extract_place_profile(
                storage, video or Path("/dev/null"),
                duration, stages, options, progress or _noop_progress,
            )

        raise ValueError(f"Неизвестный этап: {stage_name}")


# ====================================================================
# Г. Аудио
# ====================================================================

class AudioService(StageService):
    """Аудио: структура дорожки, речь, семантические звуки, птицы.

    Этапы: audio_structure, speech
    Пакеты: audioService
    """

    name = "audio"
    title = "Аудиоанализ"
    stages = ("audio_structure", "speech")

    def status(self) -> dict:
        try:
            import importlib.util
            return {
                "available": True,
                "faster_whisper": (
                    importlib.util.find_spec("faster_whisper") is not None
                ),
                "librosa": importlib.util.find_spec("librosa") is not None,
            }
        except Exception as error:
            return {"available": True, "error": str(error)[:500]}

    def structure(
        self,
        storage: Any,
        video: Path,
        prepared: dict,
        progress: ProgressFn | None = None,
        options: dict | None = None,
    ) -> dict:
        from app.services.audioService.audio_structure import extract_audio_structure
        return extract_audio_structure(
            storage, Path(video), prepared,
            progress or _noop_progress, options or {},
        )

    def speech(
        self,
        storage: Any,
        video: Path,
        prepared: dict,
        options: dict | None = None,
        progress: ProgressFn | None = None,
    ) -> dict:
        from app.services.audioService.speech import extract_speech
        return extract_speech(
            storage, Path(video), prepared,
            options or {}, progress or _noop_progress,
        )

    def run(
        self,
        stage_name: str,
        storage: Any,
        stages: dict,
        options: dict,
        progress: ProgressFn | None = None,
        video: Path | None = None,
        **kwargs: Any,
    ) -> dict:
        prepared = kwargs.get("prepared", {})

        if stage_name == "audio_structure":
            return self.structure(storage, video or Path("/dev/null"), prepared, progress or _noop_progress, options)

        if stage_name == "speech":
            return self.speech(storage, video or Path("/dev/null"), prepared, options, progress or _noop_progress)

        raise ValueError(f"Неизвестный этап: {stage_name}")


# ====================================================================
# Д. Слабые улики
# ====================================================================

class WeakCluesService(StageService):
    """Слабые и косвенные улики: фенология, птицы, ландшафт,
    архитектура, инфраструктура.

    Этапы: weak_clues (встроен в visual_analysis и location_evidence)
    Пакеты: weakCluesService
    """

    name = "weak_clues"
    title = "Слабые улики"
    stages = ("weak_clues",)

    def status(self) -> dict:
        try:
            import importlib.util
            return {
                "available": True,
                "birdnet": importlib.util.find_spec("onnxruntime") is not None,
            }
        except Exception as error:
            return {"available": True, "error": str(error)[:500]}

    def run(
        self,
        stage_name: str,
        storage: Any,
        stages: dict,
        options: dict,
        progress: ProgressFn | None = None,
        video: Path | None = None,
        **kwargs: Any,
    ) -> dict:
        if stage_name == "weak_clues":
            duration = kwargs.get("duration", 0.0)
            from app.services.visualAnalysisService.weakClues.service import collect_weak_clues
            clues = collect_weak_clues(stages, duration)
            return {
                "status": "completed",
                "result": {"clues": clues},
                "observations": [],
            }

        raise ValueError(f"Неизвестный этап: {stage_name}")


# ====================================================================
# Е. Агрегация улик
# ====================================================================

class EvidenceService(StageService):
    """Агрегация улик, сводки и структура видео.

    Этапы: location_evidence, summary, video_structure, structure
    Пакеты: geoInspectService, summarizationService, reportingService
    """

    name = "evidence"
    title = "Агрегация улик"
    stages = ("location_evidence", "summary", "video_structure", "structure")

    def status(self) -> dict:
        return {"available": True}

    def run(
        self,
        stage_name: str,
        storage: Any,
        stages: dict,
        options: dict,
        progress: ProgressFn | None = None,
        video: Path | None = None,
        **kwargs: Any,
    ) -> dict:
        if stage_name == "location_evidence":
            from app.services.geoInspectorService.location import extract_location_evidence
            return extract_location_evidence(storage, stages, progress or _noop_progress)

        if stage_name == "summary":
            from app.services.summarizationService.summary import extract_summary
            return extract_summary(storage, stages, progress or _noop_progress)

        if stage_name == "video_structure":
            from app.services.summarizationService.video_structure import extract_video_structure
            return extract_video_structure(storage, stages, progress or _noop_progress)

        if stage_name == "structure":
            from app.services.summarizationService.context import extract_structure
            return extract_structure(storage, stages, progress or _noop_progress)

        raise ValueError(f"Неизвестный этап: {stage_name}")


# ====================================================================
# Ж. Исследование
# ====================================================================

class ResearchService(StageService):
    """Исследование карты и генерация промптов для AI.

    Этапы: location_prompt, geo_research
    Пакеты: aiService, geoResearchService
    """

    name = "research"
    title = "Исследование"
    stages = ("location_prompt", "geo_research")

    def status(self) -> dict:
        return {"available": True}

    def prompt(
        self,
        storage: Any,
        stages: dict,
        progress: ProgressFn | None = None,
    ) -> dict:
        from app.services.aiService.stage import extract_location_prompt
        return extract_location_prompt(storage, stages, progress or _noop_progress)

    def research(self, payload: dict) -> dict:
        from app.services.geoInspectorService.geoResearch import build_research
        return build_research(payload)

    def run(
        self,
        stage_name: str,
        storage: Any,
        stages: dict,
        options: dict,
        progress: ProgressFn | None = None,
        video: Path | None = None,
        **kwargs: Any,
    ) -> dict:
        if stage_name == "location_prompt":
            return self.prompt(storage, stages, progress or _noop_progress)

        if stage_name == "geo_research":
            payload = kwargs.get("payload", {})
            return self.research(payload)

        raise ValueError(f"Неизвестный этап: {stage_name}")


# ====================================================================
# З. Карта и локализация
# ====================================================================

class MapService(StageService):
    """Карта и область поиска: локализация на карте, генерация
    гипотез, презентация области и геометрический канал BEV ↔ OSM.

    Этапы: map_localization, map_area, geo_match
    Пакеты: mapLocalizationService, mapService, geoMatchService,
            core/map_area, core/zone
    """

    name = "map"
    title = "Карта и локализация"
    stages = ("map_localization", "map_area", "geo_match")

    def status(self) -> dict:
        try:
            from app import config

            index = getattr(config, "GEO_MATCH_OSM_INDEX", None)

            return {
                "available": True,
                "geo_match_enabled": bool(
                    getattr(config, "GEO_MATCH_ENABLED", True)
                ),
                "osm_index": bool(index and Path(index).is_file()),
            }

        except Exception as error:
            return {"available": True, "error": str(error)[:500]}

    def localization(
        self,
        storage: Any,
        stages: dict,
        options: dict,
        progress: ProgressFn | None = None,
        overrides: dict | None = None,
    ) -> dict:
        from app.services.mapLocalizationService.stage import extract_map_localization
        return extract_map_localization(
            storage, stages, options, progress or _noop_progress,
            overrides=overrides,
        )

    def map_area(
        self,
        storage: Any,
        stages: dict,
        options: dict,
        progress: ProgressFn | None = None,
    ) -> dict:
        from app.core.map_area.stage import extract_map_area
        return extract_map_area(storage, stages, options, progress or _noop_progress)

    def geo_match(
        self,
        storage: Any,
        stages: dict,
        options: dict,
        progress: ProgressFn | None = None,
    ) -> dict:
        """Геометрический канал: BEV-скетч ↔ OSM."""
        from app.services.geoMatchService.stage import extract_geo_match
        return extract_geo_match(
            storage, stages, options, progress or _noop_progress,
        )

    def run(
        self,
        stage_name: str,
        storage: Any,
        stages: dict,
        options: dict,
        progress: ProgressFn | None = None,
        video: Path | None = None,
        **kwargs: Any,
    ) -> dict:
        if stage_name == "map_localization":
            return self.localization(storage, stages, options, progress or _noop_progress, kwargs.get("overrides"))

        if stage_name == "map_area":
            return self.map_area(storage, stages, options, progress or _noop_progress)

        if stage_name == "geo_match":
            return self.geo_match(storage, stages, options, progress or _noop_progress)

        raise ValueError(f"Неизвестный этап: {stage_name}")


# ====================================================================
# ServiceHub — единая точка входа
# ====================================================================

class ServiceHub:
    """Точка сборки всех сервисов анализа.

    Все вызовы внешних компонентов идут ТОЛЬКО через хаб.
    Каждая стадия пайплайна мапится на конкретный сервис.

    Маппинг стадий на сервисы:
        prepare, metadata          → ingestion
        scenes, frame_selection    → scenes
        visual_analysis, place_profile → visual
        audio_structure, speech    → audio
        weak_clues                 → weak_clues
        location_evidence, summary, video_structure, structure → evidence
        location_prompt, geo_research → research
        map_localization, map_area, geo_match → map
    """

    # Маппинг стадий пайплайна на сервисы
    STAGE_TO_SERVICE = {
        "prepare": "ingestion",
        "metadata": "ingestion",
        "scenes": "scenes",
        "frame_selection": "scenes",
        "visual_analysis": "visual",
        "place_profile": "visual",
        "audio_structure": "audio",
        "speech": "audio",
        "weak_clues": "weak_clues",
        "location_evidence": "evidence",
        "summary": "evidence",
        "video_structure": "evidence",
        "structure": "evidence",
        "location_prompt": "research",
        "geo_research": "research",
        "map_localization": "map",
        "map_area": "map",
        "geo_match": "map",
    }

    def __init__(self) -> None:
        self.ingestion = IngestionService()
        self.scenes = SceneService()
        self.visual = VisualService()
        self.audio = AudioService()
        self.weak_clues = WeakCluesService()
        self.evidence = EvidenceService()
        self.research = ResearchService()
        self.map = MapService()

    def services(self) -> list[StageService]:
        return [
            self.ingestion,
            self.scenes,
            self.visual,
            self.audio,
            self.weak_clues,
            self.evidence,
            self.research,
            self.map,
        ]

    def get(self, name: str) -> StageService:
        for service in self.services():
            if service.name == name:
                return service
        raise KeyError(f"Неизвестный сервис: {name}")

    def run_stage(
        self,
        stage_name: str,
        storage: Any,
        stages: dict,
        options: dict,
        progress: ProgressFn | None = None,
        video: Path | None = None,
        **kwargs: Any,
    ) -> dict:
        """Запустить стадию пайплайна через соответствующий сервис.

        Это основной метод, который вызывает pipeline.py вместо
        прямого импорта функций из сервисов.
        """
        service_name = self.STAGE_TO_SERVICE.get(stage_name)
        if not service_name:
            raise KeyError(f"Стадия '{stage_name}' не привязана к сервису")

        service = self.get(service_name)
        return service.run(
            stage_name, storage, stages, options,
            progress or _noop_progress, video, **kwargs,
        )

    def describe(self) -> dict:
        """Единое описание всех сервисов и их состояний."""
        return {
            "schema_version": 1,
            "services": [
                service.describe()
                for service in self.services()
            ],
        }


HUB = ServiceHub()


__all__ = [
    "AudioService",
    "EvidenceService",
    "HUB",
    "IngestionService",
    "MapService",
    "ResearchService",
    "SceneService",
    "ServiceHub",
    "StageService",
    "VisualService",
    "WeakCluesService",
]
