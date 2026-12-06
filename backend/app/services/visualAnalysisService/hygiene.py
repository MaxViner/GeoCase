"""Гигиена визуальных улик: единый фильтр accepted/rejected.

ТЗ `4.mp4` (B1, B3, E1–E4, E13). До этого модуля каждая стадия
фильтровала по-своему: ``unique_objects`` брал сырые объекты
SegFormer, ``unique_geo_clues`` — уже провалидированные улики, а
гипотеза считала кадры по третьему источнику. Счётчики расходились,
а «стена» на багажнике или ладони попадала в главные зацепки.

Здесь один проход по кадрам:

- макро-кадры (кожа/металл/гладкая текстура) не дают гео-улик;
- кадры рядом с автомобилем не дают архитектуру/воду/горы: это
  детали кузова и багажника;
- архитектура проходит только при площади, уверенности и не
  тонкой рамке;
- вода и гора требуют открытого контекста, горизонта и «не металл».

Все отказы пишутся строками в ``frame["clue_rejections"]`` и в общий
список результата, поэтому отчёт может показать причину.
"""

from __future__ import annotations

from app.services.visualAnalysisService.validation import (
    BUILDING_LABELS,
    CAR_LABELS,
    GRASS_LABELS,
    MOUNTAIN_LABELS,
    POLE_LABELS,
    SETTLEMENT_LABELS,
    TREE_LABELS,
    WATER_LABELS,
    evidence,
    has_mountain,
    has_road,
    has_water,
)

# Метки, которые на макро-кадре и рядом с машиной почти всегда
# являются текстурой находки/кузова, а не сценой.
ARCH_LABELS = BUILDING_LABELS | {
    "fence",
    "fence or railing",
    "fence line",
    "railing",
    "signboard",
    "sign or plaque",
    "billboard",
    "banner",
    "earth",
    "rock",
    "stone",
    "stones",
    "rocks",
    "boulder",
    "boulders",
    "ruins",
    "ruin",
    "ruined wall",
}
TERRAIN_ARCH_LABELS = {
    "earth",
    "rock",
    "stone",
    "stones",
    "rocks",
    "boulder",
    "boulders",
}
MACRO_BANNED = (
    ARCH_LABELS
    | WATER_LABELS
    | MOUNTAIN_LABELS
    | TERRAIN_ARCH_LABELS
    | SETTLEMENT_LABELS
    | POLE_LABELS
)
CAR_CONTEXT_LABELS = (
    ARCH_LABELS
    | WATER_LABELS
    | MOUNTAIN_LABELS
    | TERRAIN_ARCH_LABELS
    | SETTLEMENT_LABELS
    | POLE_LABELS
)

# Пороги B1/E1/E4.
ARCH_MIN_AREA = 3.0
HOUSE_MIN_AREA = 8.0
ARCH_MIN_CONFIDENCE = 0.6
HOUSE_MIN_CONFIDENCE = 0.55
RUIN_MIN_CONFIDENCE = 0.5
STRICT_CONFIDENCE_LABELS = {
    "wall",
    "fence",
    "fence or railing",
    "signboard",
    "sign or plaque",
    "billboard",
}
TERRAIN_MIN_AREA = 3.0
TERRAIN_MIN_CONFIDENCE = 0.5
SETTLEMENT_MIN_STRUCTURE = 8.0
CAR_CONTEXT_SECONDS = 4.0
MIN_BBOX_AREA = 0.03
MIN_BBOX_WIDTH = 0.03
MIN_BBOX_HEIGHT = 0.02

LABELS_RU = {
    "wall": "Стена",
    "fence": "Забор",
    "signboard": "Вывеска",
    "earth": "Земля",
    "rock": "Камень",
    "house": "Дом",
    "building": "Здание",
    "water": "Вода",
    "mountain": "Гора",
}


def _bbox_fraction(item: dict, frame: dict) -> list[float] | None:
    """Привести bbox к долям кадра, если это возможно."""

    bbox = item.get("bbox")

    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None

    try:
        values = [float(value) for value in bbox]
    except (TypeError, ValueError):
        return None

    if all(-0.001 <= value <= 1.001 for value in values):
        return values

    size = frame.get("size") or []

    if len(size) != 2:
        return None

    width, height = float(size[0] or 0), float(size[1] or 0)

    if width <= 0 or height <= 0:
        return None

    return [
        values[0] / width,
        values[1] / height,
        values[2] / width,
        values[3] / height,
    ]


def _bbox_ok(item: dict, frame: dict) -> tuple[bool, str | None]:
    bbox = _bbox_fraction(item, frame)

    if bbox is None:
        # Нет геометрии — не отбраковываем только по этому признаку:
        # часть старых детекций приходит без рамки.
        return True, None

    box_width = max(0.0, bbox[2] - bbox[0])
    box_height = max(0.0, bbox[3] - bbox[1])
    area = box_width * box_height

    if area < MIN_BBOX_AREA:
        return False, (
            f"рамка слишком мала ({area * 100:.1f}% кадра): "
            "тонкая полоса или шум"
        )

    if box_width < MIN_BBOX_WIDTH or box_height < MIN_BBOX_HEIGHT:
        return False, "рамка вырождена в тонкую полосу"

    return True, None


def _confidence(item: dict) -> float:
    return float(item.get("confidence") or 0.0)


def _area(item: dict) -> float:
    value = float(item.get("area_percent") or 0.0)

    if value:
        return value

    evidence = item.get("evidence") or {}

    for key in (
        "structure_mask",
        "road_mask",
        "path_mask",
        "water_mask",
        "tree_mask",
        "grass_mask",
        "terrain_mask",
        "car_mask",
    ):
        if evidence.get(key) is not None:
            return float(evidence.get(key) or 0.0)

    return float(item.get("visibility_fraction") or 0.0) * 100.0


def _type_for(label: str, item: dict) -> str:
    value = str(item.get("type") or "")

    if value:
        return value

    if label in WATER_LABELS:
        return "water"

    if label in MOUNTAIN_LABELS:
        return "mountain"

    if label in POLE_LABELS:
        return "infrastructure"

    if label in SETTLEMENT_LABELS:
        return "settlement_trace"

    if label in TREE_LABELS | GRASS_LABELS:
        return "flora"

    if label in ARCH_LABELS:
        return "building_ruin"

    return "other"


def _car_context_timestamps(frames: list[dict]) -> list[float]:
    """Таймкоды кадров, где найден автомобиль."""

    stamps: list[float] = []

    for frame in frames:
        timestamp = frame.get("timestamp")

        if timestamp is None:
            continue

        labels = {
            str(item.get("label") or "")
            for key in ("objects", "geo_clues", "detections")
            for item in frame.get(key) or []
            if isinstance(item, dict)
        }

        if labels & CAR_LABELS:
            stamps.append(float(timestamp))

    return sorted(stamps)


def _near_car(timestamp: float | None, stamps: list[float]) -> bool:
    if timestamp is None or not stamps:
        return False

    return any(
        abs(float(timestamp) - stamp) <= CAR_CONTEXT_SECONDS
        for stamp in stamps
    )


def _reject(
    label: str,
    type_name: str,
    reason: str,
    frame: dict,
    scene_kind: str,
    source: str,
) -> dict:
    return {
        "timestamp": frame.get("timestamp"),
        "artifact": frame.get("artifact"),
        "label": label,
        "label_ru": LABELS_RU.get(label, label),
        "type": type_name,
        "reason": reason,
        "frame_kind": scene_kind,
        "scene_reason": (frame.get("scene") or {}).get("reason"),
        "source": source,
        "stage": "hygiene",
    }


def _decision(
    label: str,
    type_name: str,
    item: dict,
    frame: dict,
    scene_kind: str,
    car_context: bool,
) -> tuple[bool, str | None]:
    """Пропустить или отбраковать один объект/улику."""

    if not label:
        return False, "пустая метка"

    if scene_kind != "scene" and label in MACRO_BANNED:
        return False, (
            "макро-кадр: кожа/металл/текстура не дают гео-улик "
            f"({(frame.get('scene') or {}).get('reason') or 'макро-план'})"
        )

    if car_context and label in CAR_CONTEXT_LABELS:
        return False, (
            "рядом автомобиль (±4 с): деталь кузова или багажника, "
            "а не архитектура/вода/гора"
        )

    data = evidence(frame)

    if label in WATER_LABELS or type_name == "water":
        if has_water(frame):
            return True, None

        if data["metal_metric"] >= 55.0 and data["saturation_metric"] <= 35.0:
            return False, (
                "вода не подтверждена: серый металл/блик "
                f"(металл {data['metal_metric']:.0f}%)"
            )

        return False, (
            "вода не подтверждена: нужны маска, цвет, открытый "
            f"контекст и горизонт (маска {data['water_mask']:.1f}%, "
            f"цвет {data['water_metric']:.1f}%, "
            f"горизонт {data['horizon_ratio']:.2f})"
        )

    if label in MOUNTAIN_LABELS or type_name == "mountain":
        if has_mountain(frame):
            return True, None

        return False, (
            "гора не подтверждена: нужны небо, горизонт и верхняя "
            f"текстура (небо {data['sky_metric']:.1f}%, "
            f"горизонт {data['horizon_ratio']:.2f}, "
            f"текстура {data['upper_texture']:.1f}%)"
        )

    if type_name == "settlement_trace" or label in SETTLEMENT_LABELS:
        if (
            data["structure_mask"] >= SETTLEMENT_MIN_STRUCTURE
            and has_road(frame)
        ):
            return True, None

        return False, (
            "поселение не подтверждено: нужны остатки строения "
            f"(≥{SETTLEMENT_MIN_STRUCTURE:.0f}%) и дорога в том же кадре"
        )

    if label in ARCH_LABELS or type_name == "building_ruin":
        ok, reason = _bbox_ok(item, frame)

        if not ok:
            return False, reason or "некорректная рамка"

        area = _area(item)
        confidence = _confidence(item)

        if label in {"house", "building"}:
            if area < HOUSE_MIN_AREA:
                return False, (
                    f"архитектура мала ({area:.1f}% < "
                    f"{HOUSE_MIN_AREA:.0f}%): дальняя постройка, не улика"
                )

            if confidence < HOUSE_MIN_CONFIDENCE:
                return False, (
                    f"низкая уверенность архитектуры ({confidence:.2f})"
                )

            return True, None

        if label in TERRAIN_ARCH_LABELS:
            if area < TERRAIN_MIN_AREA:
                return False, (
                    f"текстура земли/камня мала ({area:.1f}% < "
                    f"{TERRAIN_MIN_AREA:.0f}%)"
                )

            if confidence < TERRAIN_MIN_CONFIDENCE:
                return False, (
                    f"низкая уверенность текстуры ({confidence:.2f})"
                )

            return True, None

        if area < ARCH_MIN_AREA:
            return False, (
                f"архитектура мала ({area:.1f}% < {ARCH_MIN_AREA:.0f}%): "
                "тонкая полоса или шум"
            )

        min_confidence = (
            ARCH_MIN_CONFIDENCE
            if label in STRICT_CONFIDENCE_LABELS
            else RUIN_MIN_CONFIDENCE
        )

        if confidence < min_confidence:
            return False, (
                f"низкая уверенность архитектуры ({confidence:.2f} < "
                f"{min_confidence:.2f})"
            )

        return True, None

    if label in POLE_LABELS or type_name == "infrastructure":
        if _confidence(item) >= 0.55 and _area(item) >= 1.0:
            return True, None

        return False, "опора/столб без уверенной детекции — типовая текстура"

    return True, None


def _filter_items(
    items: list,
    frame: dict,
    scene_kind: str,
    car_context: bool,
    source: str,
    rejected: list[dict],
) -> list[dict]:
    kept: list[dict] = []

    for item in items:
        if not isinstance(item, dict):
            continue

        label = str(item.get("label") or "")

        if not label:
            continue

        type_name = _type_for(label, item)
        ok, reason = _decision(
            label,
            type_name,
            item,
            frame,
            scene_kind,
            car_context,
        )

        if ok:
            kept.append(item)
        else:
            rejected.append(
                _reject(
                    label,
                    type_name,
                    reason or "не прошло гигиену",
                    frame,
                    scene_kind,
                    source,
                )
            )

    return kept


def apply(frames: list[dict]) -> dict:
    """Отфильтровать объекты, гео-улики и детекции по всем кадрам.

    Возвращает общий список отбраковки и счётчики. Кадры меняются
    на месте: ``objects``, ``geo_clues``, ``detections`` и
    ``clue_rejections``.
    """

    car_stamps = _car_context_timestamps(frames)
    rejected: list[dict] = []
    accepted_clues = 0
    car_frames = 0

    for frame in frames:
        if not isinstance(frame, dict):
            continue

        scene = frame.get("scene") or {}
        scene_kind = str(scene.get("kind") or "scene")
        timestamp = frame.get("timestamp")
        car_context = _near_car(timestamp, car_stamps)
        car_frames += int(car_context)

        frame_rejected: list[dict] = []

        frame["objects"] = _filter_items(
            list(frame.get("objects") or []),
            frame,
            scene_kind,
            car_context,
            "segformer",
            frame_rejected,
        )
        frame["geo_clues"] = _filter_items(
            list(frame.get("geo_clues") or []),
            frame,
            scene_kind,
            car_context,
            "geo_clue",
            frame_rejected,
        )
        frame["detections"] = _filter_items(
            list(frame.get("detections") or []),
            frame,
            scene_kind,
            car_context,
            "detection",
            frame_rejected,
        )

        accepted_clues += len(frame["geo_clues"])
        frame["hygiene"] = {
            "accepted_clues": len(frame["geo_clues"]),
            "rejected_clues": len(frame_rejected),
            "car_context": car_context,
        }

        existing = [
            item
            for item in frame.get("clue_rejections") or []
            if isinstance(item, dict)
        ]
        frame["clue_rejections"] = existing + frame_rejected
        rejected.extend(frame_rejected)

    return {
        "rejected": rejected,
        "accepted_clues": accepted_clues,
        "car_context_frames": car_frames,
        "car_context_timestamps": car_stamps,
    }


__all__ = [
    "ARCH_LABELS",
    "CAR_CONTEXT_SECONDS",
    "apply",
]
