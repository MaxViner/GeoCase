"""Синтетические гео-улики из семантической разметки и метрик.

Grounding DINO в slim-образе недоступен, но SegFormer и цветовые
метрики остаются. Этот модуль превращает их в улики того же формата,
что и тяжёлый детектор:

- дорога (класс road/path/bridge или асфальтовая полоса по метрикам);
- остатки строения (wall/rock и запустение рядом со зданием);
- следы земли и камней (earth/rock/sand/field).

Улики добавляются в frame["geo_clues"] и попадают в BEV, Конспект и
аналитический отчёт. Формулировки осторожные: это признаки для
проверки, а не подтверждённые объекты.
"""

from __future__ import annotations

from app.services.geoCluesService.summary import frame_summary


ROAD_LABELS = {"road", "path", "bridge"}
RUIN_LABELS = {"wall", "rock"}
BUILDING_LABELS = {
    "building",
    "house",
    "tower",
    "castle",
    "church",
    "temple",
    "column",
    "monument",
}
TERRAIN_LABELS = {"earth", "rock", "sand", "field"}
VEGETATION_LABELS = {"tree", "grass", "plant", "field"}

LABELS_RU = {
    "asphalt road or dirt road": "Асфальтовая или грунтовая дорога",
    "ruined house or wall remains": "Остатки дома или стены",
    "open ground with stones": "Открытая земля с камнями",
}


def _union_bbox(objects: list[dict]) -> list[float] | None:
    boxes = [
        item.get("bbox")
        for item in objects
        if isinstance(item.get("bbox"), list)
        and len(item["bbox"]) == 4
    ]

    if not boxes:
        return None

    return [
        round(min(box[0] for box in boxes), 4),
        round(min(box[1] for box in boxes), 4),
        round(max(box[2] for box in boxes), 4),
        round(max(box[3] for box in boxes), 4),
    ]


def _area(objects: list[dict]) -> float:
    return sum(
        float(item.get("area_percent") or 0.0)
        for item in objects
    )


def _confidence(objects: list[dict], floor: float = 0.45) -> float:
    values = [
        float(item.get("confidence") or 0.0)
        for item in objects
    ]

    return round(min(0.9, max([floor, *values])), 3)


def _clue(
    *,
    label: str,
    type_name: str,
    priority: str,
    confidence: float,
    bbox: list[float] | None,
    description: str,
    visibility: float,
    source: str,
) -> dict:
    return {
        "label": label,
        "label_ru": LABELS_RU.get(label, label),
        "confidence": confidence,
        "bbox": bbox or [0.0, 0.0, 1.0, 1.0],
        "polygon": None,
        "visibility_fraction": round(max(0.0, min(1.0, visibility)), 3),
        "shape_complexity": 0.0,
        "description": description,
        "type": type_name,
        "match_priority": priority,
        "is_strong": priority == "high",
        "segmented": True,
        "mask_area": None,
        "bbox_area": None,
        "source": source,
    }


def synthesize_frame(frame: dict) -> list[dict]:
    """Построить улики одного кадра из objects и metrics."""

    objects = [
        item
        for item in frame.get("objects") or []
        if isinstance(item, dict) and item.get("label")
    ]
    metrics = frame.get("metrics") or {}
    clues: list[dict] = []

    by_label: dict[str, list[dict]] = {}

    for item in objects:
        by_label.setdefault(item["label"], []).append(item)

    road_objects = [
        item
        for label in ROAD_LABELS
        for item in by_label.get(label, [])
    ]
    road_area = _area(road_objects)
    asphalt = float(metrics.get("asphalt") or 0.0)
    smooth_lower = float(metrics.get("smooth_lower") or 0.0)
    gray_lower = float(metrics.get("gray_lower") or 0.0)
    vegetation = float(metrics.get("vegetation") or 0.0)

    if road_area >= 1.0:
        clues.append(_clue(
            label="asphalt road or dirt road",
            type_name="terrain_trace",
            priority="medium",
            confidence=_confidence(road_objects),
            bbox=_union_bbox(road_objects),
            description=(
                "Семантическая разметка выделяет дорогу или тропинку. "
                "Проверьте её направление, покрытие и примыкания по "
                "соседним кадрам."
            ),
            visibility=road_area / 100,
            source="segformer",
        ))
    elif (
        asphalt >= 14.0
        and smooth_lower >= 22.0
        and gray_lower >= 20.0
        and vegetation <= 45.0
    ):
        clues.append(_clue(
            label="asphalt road or dirt road",
            type_name="terrain_trace",
            priority="medium",
            confidence=round(
                min(0.7, 0.35 + asphalt / 100 + smooth_lower / 200),
                3,
            ),
            bbox=[0.0, 0.5, 1.0, 1.0],
            description=(
                "Нижняя часть кадра занята ровной серой поверхностью "
                "с признаками асфальта: вероятна дорога или плотный "
                "грунт. Нужен кадр с обочиной или разметкой."
            ),
            visibility=smooth_lower / 100,
            source="metrics",
        ))

    ruin_objects = [
        item
        for label in RUIN_LABELS
        for item in by_label.get(label, [])
    ]
    building_objects = [
        item
        for label in BUILDING_LABELS
        for item in by_label.get(label, [])
    ]
    ruin_area = _area(ruin_objects)
    building_area = _area(building_objects)
    abandonment = (
        vegetation >= 8.0
        or bool(by_label.get("earth"))
        or bool(by_label.get("rock"))
        or bool(by_label.get("wall"))
    )

    if ruin_area >= 0.5 or (
        building_area >= 1.0 and abandonment
    ):
        source_objects = ruin_objects or building_objects
        priority = "high" if ruin_area >= 0.5 else "medium"
        clues.append(_clue(
            label="ruined house or wall remains",
            type_name="building_ruin",
            priority=priority,
            confidence=_confidence(source_objects),
            bbox=_union_bbox(source_objects),
            description=(
                "В кадре видны стена, кладка или контур строения, а "
                "рядом растительность, камни или открытая земля. Это "
                "признак заброшенного строения или фундамента, а не "
                "действующего дома."
            ),
            visibility=(ruin_area + building_area) / 100,
            source="segformer",
        ))

    terrain_objects = [
        item
        for label in TERRAIN_LABELS
        for item in by_label.get(label, [])
    ]
    terrain_area = _area(terrain_objects)

    if terrain_area >= 3.0 and not any(
        item["type"] == "building_ruin" for item in clues
    ):
        clues.append(_clue(
            label="open ground with stones",
            type_name="terrain_trace",
            priority="low",
            confidence=_confidence(terrain_objects, floor=0.35),
            bbox=_union_bbox(terrain_objects),
            description=(
                "Открытая земля, камни или поле. Сами по себе это "
                "слабый признак, но вместе с дорогой и остатками "
                "строения он описывает придорожный ландшафт."
            ),
            visibility=terrain_area / 100,
            source="segformer",
        ))

    return clues


def merge_into_frames(frames: list[dict]) -> int:
    """Добавить синтетические улики в кадры и пересчитать сводку.

    Существующие улики детектора не заменяются: при совпадении метки
    остаётся более уверенная. Возвращает число добавленных улик.
    """

    added = 0

    for frame in frames:
        existing = [
            item
            for item in frame.get("geo_clues") or []
            if isinstance(item, dict)
        ]
        known = {item.get("label") for item in existing}
        synthetic = [
            item
            for item in synthesize_frame(frame)
            if item.get("label") not in known
        ]

        if not synthetic:
            continue

        merged = existing + synthetic
        frame["geo_clues"] = merged
        frame["frame_summary"] = frame_summary(merged)
        added += len(synthetic)

    return added


__all__ = ["merge_into_frames", "synthesize_frame"]
