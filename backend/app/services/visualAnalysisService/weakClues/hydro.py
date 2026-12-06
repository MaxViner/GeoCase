"""4.4 Водная сеть как канал геометрии места (кейс 5).

Визуальный канал уже подтверждает воду маской и цветом. Здесь он
превращается в улику-геометрию: река + осторожный поисковый интервал
ширины + признак параллельной тропинки. Модуль не ходит в сеть и не
выдумывает измеренные метры: ``width_hint_m`` — диапазон поиска,
явно помеченный источником.

Карта использует этот же диапазон, чтобы искать реки нужной ширины
(``geoInspectorService.hydro.river_zones``), а движок — чтобы
сформулировать гипотезу «река шириной ~30–40 м и параллельная
тропинка».
"""

from __future__ import annotations

from app.services.visualAnalysisService.validation import WATER_LABELS

# Целевой класс реки для кейса 5. Это поисковый диапазон, а не
# измерение: он пересекается с визуальной оценкой и шириной из OSM.
RIVER_WIDTH_TARGET_M = (30.0, 40.0)

WATER_CLUE_LABELS = {
    "river or stream",
    "water",
    "river",
    "stream",
    "lake",
}

PATH_CLUE_LABELS = {
    "path or track",
    "path",
    "old stone path",
    "asphalt road or dirt road",
}


def _number(value, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default

    return result if result == result else default


def _water_clues(visual: dict) -> list[dict]:
    result = []

    for item in (visual or {}).get("unique_geo_clues") or []:
        if not isinstance(item, dict):
            continue

        label = str(item.get("label") or "").casefold()
        type_name = str(item.get("type") or "")

        if type_name == "water" or label in WATER_CLUE_LABELS:
            result.append(item)

    return result


def _path_clues(visual: dict) -> list[dict]:
    result = []

    for item in (visual or {}).get("unique_geo_clues") or []:
        if not isinstance(item, dict):
            continue

        label = str(item.get("label") or "").casefold()
        type_name = str(item.get("type") or "")

        if (
            label in PATH_CLUE_LABELS
            or type_name in ("road_shape", "terrain_trace")
        ):
            if "path" in label or "троп" in str(
                item.get("label_ru") or ""
            ).casefold():
                result.append(item)

    return result


def _visual_width_hint(water: dict) -> tuple[float, float] | None:
    evidence = water.get("best_evidence") or water.get("evidence") or {}
    width = evidence.get("width") or {}
    hint = width.get("width_hint_m")

    if not (isinstance(hint, (list, tuple)) and len(hint) >= 2):
        return None

    low = _number(hint[0])
    high = _number(hint[1])

    if low <= 0 or high <= 0:
        return None

    return (min(low, high), max(low, high))


def _speech_width(visual: dict) -> tuple[float, float] | None:
    for claim in (visual or {}).get("speech_claims") or []:
        if not isinstance(claim, dict):
            continue

        details = claim.get("details") or {}
        width = details.get("width_m")

        if isinstance(width, (list, tuple)) and len(width) >= 2:
            low = _number(width[0])
            high = _number(width[1])

            if low > 0 and high > 0:
                return (min(low, high), max(low, high))

    return None


def _intersect(
    left: tuple[float, float] | None,
    right: tuple[float, float] | None,
) -> tuple[float, float] | None:
    if left is None:
        return right

    if right is None:
        return left

    low = max(left[0], right[0])
    high = min(left[1], right[1])

    if low > high:
        return None

    return (low, high)


def _river_like(water: dict) -> bool:
    evidence = water.get("best_evidence") or water.get("evidence") or {}
    width = evidence.get("width") or {}

    if width.get("river_like"):
        return True

    label = str(water.get("label") or "").casefold()

    return label in {"river", "river or stream", "stream"}


def _parallel_path(visual: dict, water: dict) -> bool:
    evidence = water.get("best_evidence") or water.get("evidence") or {}
    width = evidence.get("width") or {}

    if width.get("parallel_path"):
        return True

    return bool(_path_clues(visual))


def _timestamps(visual: dict, water: dict) -> list[float]:
    values = [
        _number(item)
        for item in (water.get("timestamps") or [])
    ]
    values = [round(item, 3) for item in values if item > 0]

    if values:
        return values[:6]

    best = _number(water.get("best_timestamp"))

    return [round(best, 3)] if best > 0 else []


def build_hydro_clue(
    visual: dict,
    duration: float,
    target: tuple[float, float] = RIVER_WIDTH_TARGET_M,
) -> dict | None:
    """Собрать улику «река + ширина + параллельная тропинка».

    Возвращает ``None``, если вода не подтверждена маской и цветом.
    """

    water_clues = _water_clues(visual)

    if not water_clues:
        return None

    water = max(
        water_clues,
        key=lambda item: (
            _number(item.get("max_confidence")),
            _number(item.get("frame_count")),
        ),
    )
    speech_width = _speech_width(visual)
    visual_width = _visual_width_hint(water)
    river_like = _river_like(water)

    width = None
    source = None

    if speech_width is not None:
        width = _intersect(speech_width, target) or speech_width
        source = "speech"
    elif visual_width is not None and river_like:
        width = _intersect(visual_width, target) or visual_width
        source = (
            "visual_geometry+river_target"
            if _intersect(visual_width, target)
            else "visual_geometry"
        )
    elif river_like:
        width = target
        source = "river_target"

    parallel = _parallel_path(visual, water)
    timestamps = _timestamps(visual, water)
    width_text = (
        f"~{width[0]:g}–{width[1]:g} м"
        if width
        else "ширина не измерена"
    )
    geometry_text = (
        f"Река шириной {width_text} и параллельная тропинка"
        if parallel
        else f"Река шириной {width_text}; параллельная тропинка не подтверждена"
    )

    if source and source != "speech":
        geometry_text += (
            " (диапазон поиска по геометрии кадра и классу реки, "
            "не измерение)"
        )

    details = {
        "origin": "hydro",
        "river_width_m": list(width) if width else None,
        "width_source": source,
        "river_like": river_like,
        "parallel_path": parallel,
        "geometry_text": geometry_text,
        "timestamps": timestamps,
        "target_width_m": list(target),
        "water_label": water.get("label"),
        "width_note": (
            "Ширина — поисковый интервал; точная метрика требует "
            "масштабного объекта или OSM-тега width."
        ),
    }

    return {
        "kind": "water",
        "label": "Река и параллельная тропинка" if parallel else "Река",
        "text": geometry_text,
        "confidence": 0.55,
        "country_hints": {},
        "start": timestamps[0] if timestamps else 0.0,
        "end": float(duration or 0.0),
        "artifact": None,
        "frame_artifact": water.get("best_frame"),
        "details": details,
    }


__all__ = [
    "RIVER_WIDTH_TARGET_M",
    "build_hydro_clue",
]
