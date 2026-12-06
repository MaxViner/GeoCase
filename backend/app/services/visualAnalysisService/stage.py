"""Консолидированная стадия visual_analysis.

Один проход по ключевым кадрам объединяет пять бывших стадий:

- visual_profile — метрики и словесное описание сцены;
- object_detection — гео-улики Grounding DINO tiny + SAM2;
- ocr — текст на кропах найденных объектов (RapidOCR);
- scene_objects — семантическая разметка SegFormer (или эвристики);
- faces — лица YuNet и анонимная кластеризация.

Порядок важен: OCR идёт сразу после детекции и не декодирует видео
заново — берёт уже сохранённые кадры и рамки объектов.

Результат сохраняет старые имена полей (frames[*].metrics,
frames[*].descriptors, frames[*].objects, profile, unique_objects,
people), чтобы потребители могли перейти на новый ключ
visual_analysis без потери данных. Новые поля — segments,
geo_clues, frame_summary, detections (старый формат), counts,
text_observations, detector_error, face_available.

Файловых артефактов стадия не создаёт: кадры уже лежат в
runs/<run_id>/ и переиспользуются по artifact. OCR сохраняет только
кропы распознанных надписей.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

from PIL import Image

from app.services.visualAnalysisService.frameSelection import extract_frame_selection
from app.services.mediaService.frames import (
    analysis_frame_count,
    frames_from_selection,
    stage_frames,
)
from app.services.visualAnalysisService import (
    detection,
    faces,
    hygiene,
    landmarks,
    location_clues,
    segmentation,
    text,
)
from app.services.visualAnalysisService.metrics import (
    aggregate_profile,
    analyze_frame,
    describe_metrics,
    observation_text,
)
from app.services.visualAnalysisService.weakClues import visual as weak_visual
from app.storage import StorageService
from app.utils.errors import PauseRequested
from app.utils.observations import observation


# Доли прогресса подэтапов. Автоотбор кадров — первый подэтап:
# отбор 5, метрики 15, детекция 45, OCR 10, сегментация 20,
# лица 5, сводка 5.
SELECTION_SHARE = 5.0
METRICS_SHARE = 15.0
DETECTION_SHARE = 45.0
OCR_SHARE = 10.0
SEGMENTATION_SHARE = 20.0
FACES_SHARE = 5.0
SUMMARY_SHARE = 5.0

# Детекция гео-улик теперь включает и SAM2, поэтому её доля
# прогресса остаётся самой большой.

MAX_ERROR_EXAMPLES = 20


def extract_visual_analysis(
    storage: StorageService,
    video: Path,
    duration: float,
    stages: dict,
    options: dict,
    progress: Callable[[float, str], None],
) -> dict:
    """Собрать визуальные улики по ключевым кадрам.

    Возвращает единый result стадии: кадры с метриками, сегментами,
    детекциями и лицами, а также сводный профиль, уникальные объекты,
    людей, наблюдения и счётчики.
    """

    count = analysis_frame_count(options)

    # Первый подэтап: автоотбор кадров. Он сканирует весь ролик на
    # низком разрешении, а тяжёлые модели ниже работают только по
    # отобранным кадрам. Сбой отбора не роняет стадию: используется
    # прежняя равномерная выборка с явной причиной.
    selection = _select_frames(
        storage,
        video,
        duration,
        stages,
        options,
        _scaled(progress, 0.0, SELECTION_SHARE),
    )
    frames = frames_from_selection(selection, storage)
    selection_fallback = not bool(frames)

    if selection_fallback:
        progress(
            SELECTION_SHARE,
            "Автоотбор не дал кадров: равномерная выборка",
        )
        frames = stage_frames(
            folder=storage.folder,
            run_folder=storage.run_dir,
            video=video,
            duration=duration,
            stages=stages,
            count=count,
            prefix="visual",
        )
        selection = {
            **selection,
            "enabled": False,
            "fallback": True,
            "fallback_reason": (
                selection.get("error")
                or selection.get("fallback_reason")
                or "автоотбор не вернул кадры"
            ),
        }
    else:
        progress(
            SELECTION_SHARE,
            f"Отобрано кадров: {len(frames)}",
        )

    if not frames:
        raise RuntimeError(
            "Не удалось получить кадры для визуального анализа."
        )

    # Дальше подэтапы занимают оставшиеся 95% прогресса.
    progress = _scaled(
        progress,
        SELECTION_SHARE,
        100.0 - SELECTION_SHARE,
    )

    timings: dict[str, int] = {}
    errors: list[dict] = []

    analyzed: list[dict] = []

    started = time.perf_counter()

    for index, frame in enumerate(frames):
        progress(
            index / len(frames) * METRICS_SHARE,
            f"Визуальные метрики: кадр {index + 1} из {len(frames)}",
        )

        try:
            metrics = analyze_frame(frame["path"])
            descriptors = describe_metrics(metrics)

            with Image.open(frame["path"]) as source:
                width, height = source.size

        except Exception as error:
            if len(errors) < MAX_ERROR_EXAMPLES:
                errors.append({
                    "timestamp": frame.get("timestamp"),
                    "error": str(error)[:1000],
                })

            continue

        analyzed.append({
            "timestamp": round(float(frame["timestamp"]), 3),
            "artifact": frame["artifact"],
            "path": frame["path"],
            "size": [int(width), int(height)],
            "metrics": metrics,
            "descriptors": descriptors,
            "segments": [],
            "objects": [],
            "geo_clues": [],
            "frame_summary": None,
            "detections": [],
            "faces": [],
        })

    if not analyzed:
        detail = errors[0]["error"] if errors else "нет данных"
        raise RuntimeError(
            "Не удалось проанализировать ни одного кадра. "
            + detail
        )

    timings["metrics"] = _elapsed_ms(started)

    started = time.perf_counter()
    clue_results = detection.detect_frames(
        analyzed,
        _scaled(progress, METRICS_SHARE, DETECTION_SHARE),
    )

    for frame, result in zip(analyzed, clue_results):
        frame["geo_clues"] = result.get("geo_clues") or []
        frame["frame_summary"] = result.get("frame_summary")
        frame["detections"] = result.get("detections") or []
        frame["geo_clue_error"] = result.get("error")
        frame["geo_clue_analyzed"] = bool(
            result.get("analyzed")
        )
        frame["geo_clue_image_size"] = result.get(
            "image_size"
        )

    timings["geo_clues"] = _elapsed_ms(started)

    started = time.perf_counter()
    text_result = _run_text(
        analyzed,
        storage,
        options,
        progress,
        duration,
    )
    timings["ocr"] = _elapsed_ms(started)

    for index, frame in enumerate(analyzed):
        raw = text_result.get("raw") or []
        frame["text_observations"] = (
            raw[index] if index < len(raw) else []
        )

    started = time.perf_counter()

    # Пиксельные маски нужны geo_match для BEV-проекции дороги и
    # зданий. Пишем их в тот же run, что и артефакты кадров.
    mask_dir = storage.run_path("masks")
    mask_dir.mkdir(parents=True, exist_ok=True)

    segments_result = segmentation.extract_segments(
        analyzed,
        _scaled(
            progress,
            METRICS_SHARE + DETECTION_SHARE + OCR_SHARE,
            SEGMENTATION_SHARE,
        ),
        mask_dir=mask_dir,
    )

    segments_by_artifact = _by_artifact(
        segments_result.get("frames") or [],
        "objects",
    )

    for frame in analyzed:
        objects = segments_by_artifact.get(
            _key(frame),
            [],
        )
        frame["objects"] = objects
        frame["segments"] = objects

    # SegFormer и цветовые метрики дают дорогу, воду, транспорт,
    # растительность и остатки строения даже без тяжёлого детектора.
    # Каждая улика проходит пиксельную валидацию, макро-кадры
    # отбрасываются с причиной (ТЗ 5.1, 5.3, 5.5).
    clue_merge = location_clues.merge_into_frames(analyzed)

    # B1/E13: единый фильтр accepted/rejected. После него все
    # сводки и счётчики считаются только по прошедшим уликам.
    hygiene_result = hygiene.apply(analyzed)
    clue_merge["rejected"] = (
        list(clue_merge.get("rejected") or [])
        + list(hygiene_result.get("rejected") or [])
    )
    hygiene_rejected = len(hygiene_result.get("rejected") or [])

    landmark_result = landmarks.build(analyzed, stages)

    timings["segmentation"] = _elapsed_ms(started)

    started = time.perf_counter()
    face_available = faces.model_available()
    analyzed_faces: list[dict] = []
    face_total = 0

    if face_available:
        total = max(len(analyzed), 1)

        for index, frame in enumerate(analyzed):
            progress(
                METRICS_SHARE + DETECTION_SHARE + OCR_SHARE
                + SEGMENTATION_SHARE
                + index / total * FACES_SHARE,
                f"Поиск лиц: кадр {index + 1} из {len(analyzed)}",
            )

            found = faces.detect_faces(frame["path"])

            if not found:
                continue

            face_total += len(found)
            analyzed_faces.append({
                "timestamp": frame["timestamp"],
                "artifact": frame["artifact"],
                "faces": found,
            })

    people = faces.cluster_faces(analyzed_faces) if analyzed_faces else []

    faces_by_artifact = _by_artifact(analyzed_faces, "faces")

    for frame in analyzed:
        frame["faces"] = faces_by_artifact.get(_key(frame), [])

    timings["faces"] = _elapsed_ms(started)

    started = time.perf_counter()
    progress(
        METRICS_SHARE + DETECTION_SHARE + OCR_SHARE
        + SEGMENTATION_SHARE + FACES_SHARE,
        "Фенология и стек повторяющихся объектов",
    )

    weak = weak_visual.analyze(
        analyzed,
        storage,
        created_at=_created_at(stages),
        season_hint=(
            "summer"
            if any(
                item.get("kind") == "summer_25"
                for item in landmark_result.get("claims") or []
            )
            else None
        ),
    )

    timings["weak_clues"] = _elapsed_ms(started)

    for frame in analyzed:
        frame.pop("path", None)

    profile = aggregate_profile(analyzed)

    # Объекты макро-кадров не попадают в сводку: иначе «стена» на
    # кадре с монетами становится «главной зацепкой». Текстурная
    # разметка макро-кадра остаётся только в frame["objects"].
    scene_analyzed = [
        frame
        for frame in analyzed
        if (frame.get("scene") or {}).get("kind") == "scene"
    ]
    unique_objects = segmentation.unique_objects_from_frames(
        scene_analyzed
    )
    unique_geo_clues = detection.unique_geo_clues_from_frames(analyzed)
    unique_detections = detection.unique_detections_from_frames(analyzed)

    counts = {
        "frames": len(analyzed),
        "geo_clues_total": sum(
            len(frame["geo_clues"]) for frame in analyzed
        ),
        "strong_clues_total": sum(
            sum(
                1
                for item in frame["geo_clues"]
                if item.get("match_priority") == "high"
            )
            for frame in analyzed
        ),
        "frames_with_geo_clues": sum(
            bool(frame["geo_clues"]) for frame in analyzed
        ),
        "detections_total": sum(
            len(frame["detections"]) for frame in analyzed
        ),
        "text_fragments": int(
            (text_result.get("counts") or {}).get(
                "text_fragments",
                0,
            )
        ),
        "text_objects": len(text_result.get("observations") or []),
        "frames_with_text": sum(
            bool(frame.get("text_observations")) for frame in analyzed
        ),
        "rejected_clues_total": len(
            clue_merge.get("rejected") or []
        ),
        "hygiene_rejected_total": hygiene_rejected,
        "hygiene_car_context_frames": int(
            hygiene_result.get("car_context_frames") or 0
        ),
        "scene_frames": int(clue_merge.get("scene_frames") or 0),
        "macro_frames": int(clue_merge.get("macro_frames") or 0),
        "faces_total": face_total,
        "unique_classes": len(
            {item["label"] for item in unique_objects}
            | {item["label"] for item in unique_geo_clues}
        ),
    }

    observations = _build_observations(
        analyzed,
        profile,
        unique_objects,
        unique_geo_clues,
        people,
        face_available,
        face_total,
    )
    observations.extend(text_result.get("observations") or [])

    if landmark_result.get("items"):
        titles = ", ".join(
            item["label_ru"] for item in landmark_result["items"]
        )
        observations.append(
            observation(
                source="visual_analysis",
                start=analyzed[0]["timestamp"],
                end=analyzed[-1]["timestamp"],
                text=f"Архитектурные ориентиры: {titles}.",
                extractor="speech-claims+visual-landmarks",
                data={
                    "kind": "landmarks_summary",
                    "landmarks": landmark_result["items"],
                    "speech_claims": landmark_result["claims"],
                    "machine_generated": True,
                    "requires_review": True,
                },
            )
        )

    progress(100, "Визуальный анализ завершён")

    return {
        "frames": analyzed,
        "profile": profile,
        "unique_objects": unique_objects,
        "unique_geo_clues": unique_geo_clues,
        "unique_detections": unique_detections,
        "frame_summaries": [
            {
                "timestamp": frame["timestamp"],
                "artifact": frame["artifact"],
                **(frame["frame_summary"] or {}),
            }
            for frame in analyzed
            if frame.get("frame_summary")
        ],
        "people": people,
        "landmarks": landmark_result["items"],
        "speech_claims": landmark_result["claims"],
        "phenology": weak.get("phenology"),
        "stacked_readings": weak.get("stacked_readings") or [],
        "km_post_clues": weak.get("km_post_clues") or [],
        "weak_clue_errors": weak.get("stack_errors") or [],
        "text_observations": text_result.get("observations") or [],
        "text_fragments": counts["text_fragments"],
        "text_fallback": bool(text_result.get("fallback")),
        "text_note": text_result.get("note") or None,
        "text_error": text_result.get("error") or None,
        "text_errors": text_result.get("errors") or [],
        "observations": observations,
        "counts": counts,
        "timings_ms": timings,
        "detector_available": detection.detector_available(),
        "detector_error": detection.detector_error(),
        "geo_clue_models": detection.model_status()
        if hasattr(detection, "model_status")
        else None,
        "face_available": face_available,
        "method": segments_result.get("method"),
        "model": segments_result.get("model"),
        "segmentation_error": segments_result.get("model_error"),
        "frame_selection": selection,
        "selection_fallback": selection_fallback,
        "scene_frames": int(clue_merge.get("scene_frames") or 0),
        "macro_frames": int(clue_merge.get("macro_frames") or 0),
        "clue_rejections": clue_merge.get("rejected") or [],
        "rejected_clues_total": len(
            clue_merge.get("rejected") or []
        ),
        "hygiene_rejected_total": hygiene_rejected,
        "hygiene_car_context_frames": int(
            hygiene_result.get("car_context_frames") or 0
        ),
        "requested_frames": count,
        "sampled_frames": len(frames),
        "successful_frames": len(analyzed),
        "error_count": len(errors),
        "errors": errors,
        "segment_count": sum(
            len(frame["segments"]) for frame in analyzed
        ),
        "object_count": len(unique_objects),
        "category_count": len({
            item["category"] for item in unique_objects
        }),
        "person_count": len(people),
        "face_count": face_total,
        "frames_with_objects": sum(
            bool(frame["objects"]) for frame in analyzed
        ),
        "frames_with_faces": sum(
            bool(frame["faces"]) for frame in analyzed
        ),
        "note": _merge_note(
            "Метрики, семантическая разметка, гео-улики "
            "(Grounding DINO + SAM2), текст на кропах и лица "
            "собраны в один проход. Это визуальные улики, а не "
            "подтверждённые координаты. "
            + _selection_note(selection),
            text_result.get("note"),
        ),
    }


def _select_frames(
    storage: StorageService,
    video: Path,
    duration: float,
    stages: dict,
    options: dict,
    progress: Callable[[float, str], None],
) -> dict:
    """Запустить автоотбор как первый подэтап visual_analysis."""

    if options.get("frame_selection", True) is False:
        progress(100, "Автоотбор кадров отключён в настройках")

        return {
            "enabled": False,
            "fallback": True,
            "fallback_reason": "автоотбор отключён в настройках",
            "frames": [],
        }

    try:
        return extract_frame_selection(
            storage,
            video,
            duration,
            stages,
            options,
            progress,
        )

    except PauseRequested:
        raise

    except Exception as error:  # noqa: BLE001
        progress(
            100,
            "Автоотбор кадров недоступен: равномерная выборка",
        )

        return {
            "enabled": False,
            "fallback": True,
            "error": str(error)[:500],
            "fallback_reason": (
                "автоотбор кадров завершился ошибкой: "
                + str(error)[:200]
            ),
            "frames": [],
        }


def _build_observations(
    frames: list[dict],
    profile: dict,
    unique_objects: list[dict],
    unique_geo_clues: list[dict],
    people: list[dict],
    face_available: bool,
    face_total: int,
) -> list[dict]:
    """Сложить визуальные улики в наблюдения стадии."""

    if not frames:
        return []

    start = frames[0]["timestamp"]
    end = frames[-1]["timestamp"]
    observations: list[dict] = []

    if profile:
        observations.append(
            observation(
                source="visual_analysis",
                start=start,
                end=end,
                text=observation_text(profile),
                extractor="pillow-numpy-visual-profile",
                data={
                    "kind": "visual_profile_summary",
                    "profile": profile,
                    "sampled_frames": len(frames),
                    "machine_generated": True,
                    "requires_review": True,
                    "time_is_approximate": True,
                },
            )
        )

    if unique_objects:
        top = ", ".join(
            f"{item['label_ru']} ({item['frame_count']} кадр.)"
            for item in unique_objects[:8]
        )

        observations.append(
            observation(
                source="visual_analysis",
                start=start,
                end=end,
                text=(
                    f"Семантическая разметка: {len(unique_objects)} "
                    f"типов объектов. {top}."
                ),
                extractor="segformer-or-heuristics",
                data={
                    "kind": "scene_objects_summary",
                    "object_count": len(unique_objects),
                    "objects": unique_objects,
                    "machine_generated": True,
                    "requires_review": True,
                },
            )
        )

    if unique_geo_clues:
        strong = [
            item
            for item in unique_geo_clues
            if item.get("match_priority") == "high"
        ]
        top = ", ".join(
            f"{item['label_ru']} ({item['frame_count']} кадр.)"
            for item in unique_geo_clues[:8]
        )
        summaries = [
            frame.get("frame_summary")
            for frame in frames
            if frame.get("frame_summary")
        ]
        terrain = (
            summaries[0].get("dominant_terrain_ru")
            if summaries
            else None
        )

        observations.append(
            observation(
                source="visual_analysis",
                start=start,
                end=end,
                text=(
                    f"Гео-улики: {len(unique_geo_clues)} типов, "
                    f"из них сильных — {len(strong)}. {top}."
                    + (
                        f" Доминирующий ландшафт: {terrain}."
                        if terrain
                        else ""
                    )
                ),
                extractor="grounding-dino-tiny-sam2-hiera-tiny",
                data={
                    "kind": "geo_clue_summary",
                    "clue_count": len(unique_geo_clues),
                    "strong_clue_count": len(strong),
                    "dominant_terrain": terrain,
                    "geo_clues": unique_geo_clues,
                    "frame_summaries": summaries,
                    "machine_generated": True,
                    "requires_review": True,
                },
            )
        )

    if face_available:
        observations.append(
            observation(
                source="visual_analysis",
                start=start,
                end=end,
                text=faces.summary_text(
                    people,
                    face_total,
                    len(frames),
                ),
                extractor="opencv-yunet-faces",
                data={
                    "kind": "faces_summary",
                    "people": people,
                    "face_count": face_total,
                    "anonymous": True,
                },
            )
        )

    return observations


def _scaled(
    progress: Callable[[float, str], None],
    start: float,
    span: float,
) -> Callable[[float, str], None]:
    """Сдвинуть прогресс подэтапа в общий диапазон стадии."""

    def report(percent: float, message: str | None = None) -> None:
        value = max(0.0, min(100.0, float(percent)))
        progress(
            start + span * value / 100.0,
            message or "",
        )

    return report


def _key(frame: dict) -> str:
    """Ключ кадра для сопоставления результатов подэтапов."""

    artifact = frame.get("artifact")

    if artifact:
        return str(artifact)

    return f"t:{round(float(frame.get('timestamp') or 0), 3)}"


def _created_at(stages: dict) -> str | None:
    """Дата создания файла из стадии metadata (если уже есть)."""

    result = stages.get("metadata", {}).get("result", {})
    value = result.get("created_at")

    return str(value) if value else None


def _by_artifact(
    frames: list[dict],
    field: str,
) -> dict[str, list]:
    """Разложить поле кадров по artifact или таймкоду."""

    result: dict[str, list] = {}

    for frame in frames:
        result[_key(frame)] = list(frame.get(field) or [])

    return result


def _elapsed_ms(started: float) -> int:
    """Перевести прошедшее время в целые миллисекунды."""

    return int(round((time.perf_counter() - started) * 1000))


def _run_text(
    frames: list[dict],
    storage: StorageService,
    options: dict,
    progress: Callable[[float, str], None],
    duration: float,
) -> dict:
    """Запустить OCR как подэтап, не роняя стадию из-за модели."""

    empty = {
        "observations": [],
        "raw": [],
        "counts": {
            "text_fragments": 0,
            "text_objects": 0,
            "frames_checked": 0,
            "frames_total": len(frames),
            "frames_with_text": 0,
        },
        "fallback": False,
        "note": "",
        "error": None,
        "errors": [],
    }

    start = METRICS_SHARE + DETECTION_SHARE

    if not options.get("ocr", True):
        progress(start + OCR_SHARE, "Текст на кадрах отключён")
        return empty

    try:
        return text.run(
            frames,
            storage,
            _scaled(progress, start, OCR_SHARE),
            detector_error=detection.detector_error(),
            duration=duration,
        )

    except PauseRequested:
        raise

    except Exception as error:  # noqa: BLE001
        empty["error"] = str(error)[:500]
        empty["note"] = "OCR пропущен: подэтап завершился ошибкой."

        return empty


def _selection_note(selection: dict) -> str:
    if selection.get("fallback"):
        reason = selection.get("fallback_reason") or "нет данных"
        return f"Автоотбор кадров не сработал ({reason}); взята равномерная выборка."

    return (
        "Автоотбор: просканировано "
        f"{selection.get('scanned_frames', 0)} → отобрано "
        f"{selection.get('selected_frames', 0)} кадров."
    )


def _merge_note(base: str, extra: str | None) -> str:
    extra = str(extra or "").strip()

    if not extra:
        return base

    return f"{base} {extra}"
