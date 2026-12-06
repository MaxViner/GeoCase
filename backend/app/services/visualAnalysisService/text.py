"""Текст на кадрах внутри visual_analysis.

OCR не запускается по полным кадрам: детектор гео-улик уже нашёл
объекты, у которых бывает читаемый текст (км-столб, стела, знак
населённого пункта, вывеска, остановка). По кропам этих объектов
работает RapidOCR с русским rec-словарём — это дешевле и точнее,
чем распознавать весь кадр.

Даже если детектор недоступен, стадия не падает: включается
запасной путь по полным кадрам, уменьшенным до ширины 1280, а в
результат попадает явная пометка. Результаты кадров сохраняются в
checkpoint, поэтому повторный запуск дочитывает только недоделанные
кадры.

Один объект, попавший в несколько соседних кадров, даёт одну
улику: прочтения нормализуются, побеждает большинство, доля
повторов сохраняется в data["share"].
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Callable
from uuid import uuid4

import numpy as np
from PIL import Image

from app.config import (
    OCR_CLASSES,
    OCR_CROP_MARGIN,
    OCR_FULL_FRAME_WIDTH,
    OCR_LANGUAGES,
    OCR_MIN_CONFIDENCE,
    OCR_MIN_CROP_HEIGHT,
    OCR_MIN_CROP_WIDTH,
    OCR_REC_DICT,
    OCR_REC_MODEL,
    OCR_TEXT_SCORE,
    OCR_TRACK_MAX_AREA_RATIO,
    OCR_TRACK_MAX_DISTANCE,
    OCR_TRACK_MAX_GAP_SECONDS,
)
from app.storage import StorageService
from app.utils.observations import observation
from app.utils.packages import package_version


CHECKPOINT_NAME = "visual_text_checkpoint.json"
CHECKPOINT_SAVE_EVERY = 5
FALLBACK_NOTE = "OCR по полным кадрам, детектор недоступен"

_NON_WORD = re.compile(r"[^\w\s]+", re.UNICODE)
_SPACES = re.compile(r"\s+")


@lru_cache(maxsize=1)
def engine():
    """Лениво загруженный RapidOCR с русским rec-словарём.

    Библиотека импортируется здесь, чтобы отсутствие
    rapidocr-onnxruntime не ломало импорт стадии и остальные
    подэтапы визуального анализа.
    """

    from rapidocr_onnxruntime import RapidOCR
    from rapidocr_onnxruntime.ch_ppocr_v3_rec import (
        TextRecognizer,
    )

    from app.utils.device import onnx_use_cuda

    reader = RapidOCR(use_angle_cls=False)

    if OCR_REC_MODEL.is_file() and OCR_REC_DICT.is_file():
        # Стандартная rec-модель RapidOCR — китайская. Подменяем
        # только распознаватель: детектор строк остаётся штатным.
        reader.text_recognizer = TextRecognizer({
            "model_path": str(OCR_REC_MODEL),
            "keys_path": str(OCR_REC_DICT),
            "use_cuda": onnx_use_cuda(),
            "rec_batch_num": 6,
            "rec_img_shape": [3, 48, 320],
        })

    return reader


def available() -> bool:
    """Установлен ли OCR-движок."""

    try:
        engine()

    except Exception:  # noqa: BLE001
        return False

    return True


def recognize_image(array) -> list[dict]:
    """Распознать текст на массиве RGB (для dev-инструментов)."""

    return _read_array(engine(), np.asarray(array))


def run(
    frames: list[dict],
    storage: StorageService,
    progress: Callable[[float, str], None],
    *,
    detector_error: str | None = None,
    duration: float = 0.0,
) -> dict:
    """Распознать текст на кропах объектов и склеить повторы.

    frames — кадры visual_analysis с path, artifact, size, geo_clues.
    Возвращает агрегированные наблюдения (одно на объект), карту
    сырых наблюдений по кадрам, счётчики и пометку о запасном пути.
    """

    if not frames:
        return _empty()

    try:
        reader = engine()

    except Exception as error:  # noqa: BLE001
        return _empty(
            error=f"OCR недоступен: {str(error)[:500]}",
            note="OCR пропущен: движок не загрузился.",
        )

    checkpoint_path = storage.folder / CHECKPOINT_NAME
    checkpoint = _load_checkpoint(
        checkpoint_path,
        duration=duration,
    )

    raw_by_frame: list[list[dict]] = []
    errors: list[dict] = []
    crops_found = 0
    checked = 0
    fallback = False

    # Первый проход: понять, есть ли вообще кропы. Запасной путь
    # включается только когда детектор действительно недоступен.
    if detector_error:
        crops_found = sum(
            len(select_crops(frame)) for frame in frames
        )

    fallback = bool(detector_error) and crops_found == 0

    for index, frame in enumerate(frames):
        key = _frame_key(frame)
        cached = checkpoint.get(key)

        if cached is not None:
            raw_by_frame.append(cached)
            continue

        if index % 3 == 0 or index == len(frames) - 1:
            progress(
                (index + 1) / len(frames) * 100.0,
                f"Текст на кадрах: {index + 1} из {len(frames)}",
            )

        checked += 1

        try:
            if fallback:
                recognized, note = _recognize_full_frame(
                    reader,
                    frame,
                    storage,
                )
            else:
                recognized, note = _recognize_crops(
                    reader,
                    frame,
                    storage,
                )

        except Exception as error:  # noqa: BLE001
            recognized = []
            note = None

            if len(errors) < 20:
                errors.append({
                    "timestamp": frame.get("timestamp"),
                    "error": str(error)[:500],
                })

        if note:
            frame["text_note"] = note

        raw_by_frame.append(recognized)
        checkpoint[key] = recognized

        if (checked % CHECKPOINT_SAVE_EVERY == 0
                or index == len(frames) - 1):
            _save_checkpoint(
                checkpoint_path,
                checkpoint,
                duration=duration,
            )

    _save_checkpoint(
        checkpoint_path,
        checkpoint,
        duration=duration,
    )

    aggregated = aggregate(raw_by_frame)

    observations = [item for item in aggregated]

    total_frames = len(frames)
    text_frames = sum(bool(items) for items in raw_by_frame)
    note = ""

    if fallback:
        note = FALLBACK_NOTE
    elif detector_error:
        note = (
            "Детектор гео-улик недоступен, но кропы уже были "
            "сохранены в checkpoint."
        )
    elif not aggregated:
        note = "Детектор не нашёл объектов, у которых ожидается текст."

    return {
        "observations": observations,
        "raw": raw_by_frame,
        "counts": {
            "text_fragments": sum(
                len(items) for items in raw_by_frame
            ),
            "text_objects": len(aggregated),
            "frames_checked": checked,
            "frames_total": total_frames,
            "frames_with_text": text_frames,
        },
        "fallback": fallback,
        "note": note,
        "error": "; ".join(
            item["error"] for item in errors
        ) or None,
        "errors": errors,
    }


def select_crops(frame: dict) -> list[dict]:
    """Кропы объектов из разрешённых OCR-классов."""

    size = _frame_size(frame)
    selected: list[dict] = []

    for clue in frame.get("geo_clues") or []:
        if not isinstance(clue, dict):
            continue

        label = clue.get("label")

        if label not in OCR_CLASSES:
            continue

        confidence = _number(clue.get("confidence"))

        if confidence < OCR_MIN_CONFIDENCE:
            continue

        bbox = _pixel_bbox(clue.get("bbox"), size)

        if bbox is None:
            continue

        crop = _expand(
            bbox,
            width_pad=(bbox[2] - bbox[0]) * OCR_CROP_MARGIN,
            height_pad=(bbox[3] - bbox[1]) * OCR_CROP_MARGIN,
            size=size,
        )

        if crop[2] - crop[0] < OCR_MIN_CROP_WIDTH:
            continue

        if crop[3] - crop[1] < OCR_MIN_CROP_HEIGHT:
            continue

        selected.append({
            "label": label,
            "label_ru": OCR_CLASSES[label].get("label_ru"),
            "text_kind": OCR_CLASSES[label].get("kind"),
            "crop_bbox": [round(value, 2) for value in crop],
            "detector_confidence": round(confidence, 3),
        })

    return selected


def aggregate(raw_by_frame: list[list[dict]]) -> list[dict]:
    """Склеить повторы соседних кадров в одну улику на объект."""

    tracks = _tracks(raw_by_frame)
    return [
        _aggregate_track(track)
        for track in tracks
        if track["items"]
    ]


def _recognize_crops(
    reader,
    frame: dict,
    storage: StorageService,
) -> tuple[list[dict], str | None]:
    crops = select_crops(frame)

    if not crops:
        return [], None

    path = frame.get("path")

    if not path:
        return [], None

    size = _frame_size(frame)

    with Image.open(path) as source:
        image = source.convert("RGB")
        width, height = image.size

        if size is None:
            size = (width, height)

        observations = []

        for crop in crops:
            left, top, right, bottom = _clip(
                crop["crop_bbox"],
                (width, height),
            )

            if right <= left or bottom <= top:
                continue

            patch = image.crop((left, top, right, bottom))
            array = np.asarray(patch)

            lines = _read_array(reader, array)

            if not lines:
                continue

            text = " ".join(item["text"] for item in lines)
            score = _mean_score(lines)
            line_boxes = _line_boxes(
                lines,
                offset=(left, top),
                size=(width, height),
            )
            bbox = _union([
                [box["left"], box["top"], box["right"], box["bottom"]]
                for box in line_boxes
            ]) or [
                left / width,
                top / height,
                right / width,
                bottom / height,
            ]

            artifact = _save_crop(
                storage,
                patch,
                prefix="text",
            )

            observations.append(_build_observation(
                frame=frame,
                text=text,
                score=score,
                bbox=bbox,
                artifact=artifact,
                crop=crop,
                lines=lines,
                frame_size=(width, height),
                fallback=False,
            ))

    return observations, None


def _recognize_full_frame(
    reader,
    frame: dict,
    storage: StorageService,
) -> tuple[list[dict], str]:
    """Запасной путь: OCR по кадру, уменьшенному до 1280 px."""

    path = frame.get("path")

    if not path:
        return [], FALLBACK_NOTE

    with Image.open(path) as source:
        image = source.convert("RGB")
        width, height = image.size

        if width > OCR_FULL_FRAME_WIDTH:
            scale = OCR_FULL_FRAME_WIDTH / width
            image = image.resize((
                OCR_FULL_FRAME_WIDTH,
                max(1, int(round(height * scale))),
            ), Image.LANCZOS)

        scaled_width, scaled_height = image.size
        array = np.asarray(image)
        lines = _read_array(reader, array)

        observations = []

        for item in lines:
            box = item["box"]

            if box is None:
                continue

            left, top, right, bottom = _clip(
                box,
                (scaled_width, scaled_height),
            )

            if right <= left or bottom <= top:
                continue

            patch = image.crop((left, top, right, bottom))
            artifact = _save_crop(
                storage,
                patch,
                prefix="text_full",
            )

            observations.append(_build_observation(
                frame=frame,
                text=item["text"],
                score=item["score"],
                bbox=[
                    left / scaled_width,
                    top / scaled_height,
                    right / scaled_width,
                    bottom / scaled_height,
                ],
                artifact=artifact,
                crop=None,
                lines=[item],
                frame_size=(scaled_width, scaled_height),
                fallback=True,
            ))

    return observations, FALLBACK_NOTE


def _read_array(reader, array: np.ndarray) -> list[dict]:
    """Прогнать массив через RapidOCR и привести формат строк."""

    if array.ndim == 2:
        array = np.stack([array] * 3, axis=-1)

    if array.dtype != np.uint8:
        array = np.clip(array, 0, 255).astype(np.uint8)

    result, _ = reader(array, text_score=OCR_TEXT_SCORE)

    if not result:
        return []

    lines = []

    for item in result:
        if len(item) < 3:
            continue

        polygon, text, score = item[0], item[1], item[2]
        text = " ".join(str(text).split())

        if not text:
            continue

        box = _polygon_box(polygon)

        if box is None:
            continue

        lines.append({
            "text": text,
            "score": _score(score),
            "box": box,
        })

    return lines


def _polygon_box(polygon) -> list[float] | None:
    """Рамка полигона независимо от порядка вершин.

    RapidOCR отдаёт TL, TR, BR, BL, но порядок не гарантирован
    сторонними моделями — поэтому берём min/max по обеим осям.
    """

    try:
        points = [
            (float(point[0]), float(point[1]))
            for point in polygon
        ]

    except (TypeError, ValueError, IndexError):
        return None

    if len(points) < 3:
        return None

    xs = [point[0] for point in points]
    ys = [point[1] for point in points]

    return [
        min(xs),
        min(ys),
        max(xs),
        max(ys),
    ]


def _line_boxes(
    lines: list[dict],
    *,
    offset: tuple[int, int],
    size: tuple[int, int],
) -> list[dict]:
    """Нормализовать рамки строк внутри кропа."""

    width, height = size
    left_offset, top_offset = offset
    result = []

    for item in lines:
        box = item.get("box")

        if box is None:
            continue

        result.append({
            "left": (left_offset + box[0]) / width,
            "top": (top_offset + box[1]) / height,
            "right": (left_offset + box[2]) / width,
            "bottom": (top_offset + box[3]) / height,
        })

    return result


def _build_observation(
    *,
    frame: dict,
    text: str,
    score: float,
    bbox: list[float],
    artifact: str | None,
    crop: dict | None,
    lines: list[dict],
    frame_size: tuple[int, int],
    fallback: bool,
) -> dict:
    classes = (
        OCR_CLASSES.get(crop["label"], {})
        if crop
        else {}
    )
    data = {
        "kind": "text_observation",
        "version": package_version("rapidocr-onnxruntime"),
        "languages": list(OCR_LANGUAGES),
        "class_label": crop.get("label") if crop else None,
        "class_label_ru": classes.get("label_ru"),
        "text_kind": classes.get("kind"),
        "detector_confidence": (
            crop.get("detector_confidence") if crop else None
        ),
        "crop_bbox_pixels": (
            crop.get("crop_bbox") if crop else None
        ),
        "frame_size": [int(frame_size[0]), int(frame_size[1])],
        "lines": [
            {
                "text": item["text"],
                "score": round(float(item["score"]), 3),
            }
            for item in lines
        ],
        "fallback": fallback,
        "time_is_approximate": True,
        "machine_generated": True,
        "requires_review": True,
    }

    if fallback:
        data["note"] = FALLBACK_NOTE

    return observation(
        source="visual_analysis",
        start=float(frame.get("timestamp") or 0.0),
        end=float(frame.get("timestamp") or 0.0),
        text=text,
        artifact=artifact,
        frame_artifact=frame.get("artifact"),
        bbox=[
            round(min(1.0, max(0.0, float(value))), 4)
            for value in bbox
        ],
        recognition_score=round(min(1.0, max(0.0, score)), 3),
        extractor="rapidocr",
        data=data,
    )


def _tracks(raw_by_frame: list[list[dict]]) -> list[dict]:
    """Собрать дорожки одного объекта по соседним кадрам."""

    tracks: list[dict] = []

    for items in raw_by_frame:
        # В одном кадре два разных объекта не должны склеиться в
        # одну дорожку, поэтому занятые треки сбрасываются на кадр.
        used: set[int] = set()

        for item in items:
            moment = float(item.get("start") or 0.0)
            bbox = _normalized_bbox(item.get("bbox"))
            kind = (item.get("data") or {}).get("text_kind")

            best = None
            best_distance = None

            for index, track in enumerate(tracks):
                if index in used:
                    continue

                if track["kind"] != kind:
                    continue

                if moment - track["last_ts"] > OCR_TRACK_MAX_GAP_SECONDS:
                    continue

                if not _same_object(track["bbox"], bbox):
                    continue

                distance = _center_distance(track["bbox"], bbox)

                if best is None or distance < best_distance:
                    best = index
                    best_distance = distance

            if best is None:
                tracks.append({
                    "kind": kind,
                    "bbox": bbox,
                    "first_ts": moment,
                    "last_ts": moment,
                    "items": [item],
                })
                used.add(len(tracks) - 1)
            else:
                track = tracks[best]
                track["last_ts"] = moment
                track["bbox"] = bbox
                track["items"].append(item)
                used.add(best)

    return tracks


def _aggregate_track(track: dict) -> dict:
    """Выбрать лучшее прочтение и долю его повторов."""

    items = track["items"]
    counts: Counter = Counter()
    scores: dict[str, list[float]] = {}

    for item in items:
        key = _normalize(item.get("text"))
        counts[key] += 1
        scores.setdefault(key, []).append(
            float(item.get("recognition_score") or 0.0)
        )

    best_key = max(
        counts,
        key=lambda value: (
            counts[value],
            sum(scores[value]) / max(1, len(scores[value])),
        ),
    )
    best = max(
        (
            item
            for item in items
            if _normalize(item.get("text")) == best_key
        ),
        key=lambda item: float(
            item.get("recognition_score") or 0.0
        ),
    )
    share = round(counts[best_key] / max(1, len(items)), 3)
    data = dict(best.get("data") or {})
    data.update({
        "frames": len(items),
        "share": share,
        "best_reading": best.get("text"),
        "variants": [
            {"text": value, "count": count}
            for value, count in counts.most_common(5)
        ],
    })

    return {
        **best,
        "start": round(track["first_ts"], 3),
        "end": round(track["last_ts"], 3),
        "data": data,
    }


def _same_object(first: list[float], second: list[float]) -> bool:
    if not first or not second:
        return False

    area_first = _area(first)
    area_second = _area(second)

    if area_first <= 0 or area_second <= 0:
        return False

    ratio = max(area_first, area_second) / min(
        area_first,
        area_second,
    )

    if ratio > OCR_TRACK_MAX_AREA_RATIO:
        return False

    return (
        _center_distance(first, second)
        <= OCR_TRACK_MAX_DISTANCE
    )


def _center_distance(first, second) -> float:
    ax = (first[0] + first[2]) / 2.0
    ay = (first[1] + first[3]) / 2.0
    bx = (second[0] + second[2]) / 2.0
    by = (second[1] + second[3]) / 2.0

    return math.hypot(ax - bx, ay - by)


def _area(bbox) -> float:
    return max(0.0, bbox[2] - bbox[0]) * max(
        0.0,
        bbox[3] - bbox[1],
    )


def _normalized_bbox(value) -> list[float]:
    if not value or len(value) < 4:
        return []

    left, top, right, bottom = (
        float(value[0]),
        float(value[1]),
        float(value[2]),
        float(value[3]),
    )

    return [
        min(left, right),
        min(top, bottom),
        max(left, right),
        max(top, bottom),
    ]


def _normalize(value) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = _NON_WORD.sub(" ", text)
    text = _SPACES.sub(" ", text).strip().casefold()

    return text


def _save_crop(
    storage: StorageService,
    image: Image.Image,
    *,
    prefix: str,
) -> str | None:
    try:
        path = storage.run_path(
            f"{prefix}_{uuid4().hex[:12]}.jpg"
        )
        image.convert("RGB").save(path, quality=92)

        return storage.relative(path)

    except Exception:  # noqa: BLE001
        return None


def _frame_size(frame: dict) -> tuple[int, int] | None:
    size = frame.get("size") or frame.get("geo_clue_image_size")

    if not isinstance(size, (list, tuple)) or len(size) < 2:
        return None

    try:
        width, height = int(size[0]), int(size[1])

    except (TypeError, ValueError):
        return None

    if width <= 0 or height <= 0:
        return None

    return width, height


def _pixel_bbox(
    value,
    size: tuple[int, int] | None,
) -> list[float] | None:
    if not value or len(value) < 4:
        return None

    try:
        bbox = [float(item) for item in value[:4]]

    except (TypeError, ValueError):
        return None

    if size is not None:
        bbox = _clip(bbox, size)

    if bbox[2] <= bbox[0] or bbox[3] <= bbox[1]:
        return None

    return bbox


def _clip(
    bbox,
    size: tuple[int, int],
) -> list[float]:
    width, height = size
    left, top, right, bottom = (
        float(bbox[0]),
        float(bbox[1]),
        float(bbox[2]),
        float(bbox[3]),
    )

    if left > right:
        left, right = right, left

    if top > bottom:
        top, bottom = bottom, top

    return [
        max(0.0, min(float(width), left)),
        max(0.0, min(float(height), top)),
        max(0.0, min(float(width), right)),
        max(0.0, min(float(height), bottom)),
    ]


def _expand(
    bbox,
    *,
    width_pad: float,
    height_pad: float,
    size: tuple[int, int],
) -> list[float]:
    return _clip(
        [
            bbox[0] - width_pad,
            bbox[1] - height_pad,
            bbox[2] + width_pad,
            bbox[3] + height_pad,
        ],
        size,
    )


def _union(boxes: list[list[float]]) -> list[float] | None:
    boxes = [box for box in boxes if box]

    if not boxes:
        return None

    return [
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    ]


def _mean_score(lines: list[dict]) -> float:
    if not lines:
        return 0.0

    return sum(float(item["score"]) for item in lines) / len(lines)


def _score(value) -> float:
    try:
        return min(1.0, max(0.0, float(value)))

    except (TypeError, ValueError):
        return 0.0


def _number(value) -> float:
    try:
        return float(value)

    except (TypeError, ValueError):
        return 0.0


def _frame_key(frame: dict) -> str:
    return f"t:{round(float(frame.get('timestamp') or 0.0), 3)}"


def _load_checkpoint(path: Path, *, duration: float) -> dict:
    if not path.is_file():
        return {}

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))

    except (OSError, ValueError):
        return {}

    if not isinstance(payload, dict):
        return {}

    saved_duration = payload.get("duration")

    if saved_duration is not None:
        try:
            if abs(float(saved_duration) - float(duration)) > 0.5:
                return {}

        except (TypeError, ValueError):
            return {}

    frames = payload.get("frames")

    return frames if isinstance(frames, dict) else {}


def _save_checkpoint(
    path: Path,
    frames: dict,
    *,
    duration: float,
) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(
                {
                    "duration": float(duration),
                    "frames": frames,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        temporary.replace(path)

    except OSError:
        pass


def _empty(
    *,
    error: str | None = None,
    note: str = "",
) -> dict:
    return {
        "observations": [],
        "raw": [],
        "counts": {
            "text_fragments": 0,
            "text_objects": 0,
            "frames_checked": 0,
            "frames_total": 0,
            "frames_with_text": 0,
        },
        "fallback": False,
        "note": note,
        "error": error,
        "errors": [],
    }


__all__ = [
    "FALLBACK_NOTE",
    "aggregate",
    "available",
    "engine",
    "recognize_image",
    "run",
    "select_crops",
]
