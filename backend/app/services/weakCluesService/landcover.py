"""4.1 Ландшафт ∩ карты покрова.

Быстрый путь (без растров): классы покрова со сцены (лес/поле/луг/
болото) → широтная полоса вероятного распространения + опционально
пересечение с OSM-землепользованием (landuse/natural) через Overpass.

ТЗ §4.1 приёмка: кадр «смешанный лес с поляной» оставляет в
пересечении только зоны смешанных лесов. Здесь это реализуется как
band-зона пояса смешанных лесов, сужаемая полигоном OSM-лесов.
"""

from __future__ import annotations

from app.config import MAP_SEARCH_OVERPASS_URLS
from app.services.ghostMapService.common.http import HttpError, request_json

# Класс покрова со сцены → широтный пояс (для средней полосы РФ).
COVER_BANDS = {
    "mixed_forest": (52.0, 60.0, "смешанный лес"),
    "conifer_forest": (55.0, 66.0, "тайга / хвойный лес"),
    "broadleaf_forest": (47.0, 56.0, "широколиственный лес"),
    "field": (50.0, 60.0, "пашня / поле"),
    "meadow": (50.0, 61.0, "луг"),
    "wetland": (52.0, 64.0, "болото"),
    "steppe": (45.0, 54.0, "степь"),
    "tundra": (66.0, 72.0, "тундра"),
}

# Синонимы подписей сцены/метрик → канонический класс покрова.
LABEL_TO_COVER = {
    "mixed forest": "mixed_forest",
    "birch and mixed forest": "mixed_forest",
    "birch": "mixed_forest",
    "broadleaf trees": "broadleaf_forest",
    "conifers": "conifer_forest",
    "conifer forest": "conifer_forest",
    "forest": "mixed_forest",
    "field": "field",
    "farmland": "field",
    "crop field": "field",
    "meadow": "meadow",
    "grass": "meadow",
    "wetland": "wetland",
    "marsh": "wetland",
    "steppe": "steppe",
    "tundra": "tundra",
}

# OSM-тег landuse/natural → канонический класс покрова.
OSM_TO_COVER = {
    "forest": "mixed_forest",
    "natural=wood": "mixed_forest",
    "farmland": "field",
    "meadow": "meadow",
    "grass": "meadow",
    "wetland": "wetland",
    "orchard": "field",
}

OVERPASS_TIMEOUT = 30


def covers_from_labels(labels) -> list[str]:
    """Канонические классы покрова из списка подписей сцены/объектов."""

    result: list[str] = []

    for label in labels or []:
        key = str(label or "").strip().casefold().replace("_", " ")
        cover = LABEL_TO_COVER.get(key)

        if cover and cover not in result:
            result.append(cover)

    return result


def covers_from_metrics(metrics: dict) -> list[str]:
    """Классы покрова из цветовых метрик кадра (эвристика)."""

    covers: list[str] = []
    vegetation = float(metrics.get("vegetation") or 0.0)
    conifer = float(metrics.get("conifer") or 0.0)
    broadleaf = float(metrics.get("broadleaf") or 0.0)
    water = float(metrics.get("water") or 0.0)
    grass = float(metrics.get("green_grass") or 0.0) + float(
        metrics.get("dry_grass") or 0.0
    )

    # Нет ни одного сигнала (пустой кадр/нет данных) — не гадаем.
    if not any((vegetation, conifer, broadleaf, water, grass)):
        return covers

    if conifer >= 5 and broadleaf >= 3:
        covers.append("mixed_forest")
    elif conifer >= 6:
        covers.append("conifer_forest")
    elif broadleaf >= 6:
        covers.append("broadleaf_forest")

    if vegetation < 3 and water < 3 and grass < 3:
        covers.append("field")
    elif grass >= 6 and vegetation < 8:
        covers.append("meadow")

    if water >= 12 and vegetation >= 8:
        covers.append("wetland")

    return covers


def _band_for(covers: list[str]) -> dict | None:
    """Объединить полосы выбранных классов (пересечение по широте)."""

    bands = [COVER_BANDS[c] for c in covers if c in COVER_BANDS]

    if not bands:
        return None

    lat_min = max(b[0] for b in bands)
    lat_max = min(b[1] for b in bands)

    # Пересечение пусто (классы из разных поясов) — берём объединение.
    if lat_min > lat_max:
        lat_min = min(b[0] for b in bands)
        lat_max = max(b[1] for b in bands)

    labels = ", ".join(sorted({b[2] for b in bands}))

    return {"lat_min": lat_min, "lat_max": lat_max, "labels": labels}


def landcover_zone(
    labels=None,
    metrics: dict | None = None,
    *,
    confidence: float = 0.5,
) -> dict | None:
    """Полоса-зона из классов покрова сцены (оффлайн-путь)."""

    covers = covers_from_labels(labels) + covers_from_metrics(metrics or {})
    covers = list(dict.fromkeys(covers))

    if not covers:
        return None

    band = _band_for(covers)

    if not band:
        return None

    # «Лес с поляной» (mixed_forest + field/meadow) — честный смешанный
    # пояс, чуть увереннее одиночного класса.
    if "mixed_forest" in covers and len(covers) > 1:
        confidence = min(0.8, confidence + 0.1)

    return {
        "kind": "band",
        "geometry": {"lat_min": band["lat_min"], "lat_max": band["lat_max"]},
        "time_window": None,
        "confidence": round(confidence, 2),
        "source_table": "scene:landcover",
        "hard": False,
        "label": f"Покров: {band['labels']}",
        "implies": {
            "region": [band["lat_min"], band["lat_max"]],
            "notes": band["labels"],
        },
        "covers": covers,
    }


def _overpass_landuse(lat: float, lon: float, radius_m: int) -> list[dict]:
    """OSM landuse/natural в окрестности (Overpass)."""

    query = (
        "[out:json][timeout:{t}];\n"
        "(\n"
        "  way(around:{r},{lat},{lon})[landuse];\n"
        "  way(around:{r},{lat},{lon})[natural~\"wood|wetland|meadow\"];\n"
        ");\n"
        "out center tags;\n"
    ).format(lat=lat, lon=lon, r=radius_m, t=OVERPASS_TIMEOUT)

    try:
        payload = request_json(
            MAP_SEARCH_OVERPASS_URLS,
            method="GET",
            params={"data": query},
            timeout=OVERPASS_TIMEOUT,
            attempts=2,
            backoff=1.0,
        )
    except HttpError:
        return []

    return payload.get("elements") or []


def osm_covers(elements: list[dict]) -> list[str]:
    """Канонические классы покрова из OSM-элементов."""

    covers: list[str] = []

    for el in elements or []:
        tags = (el.get("tags") or {})
        landuse = tags.get("landuse")
        natural = tags.get("natural")
        cover = OSM_TO_COVER.get(landuse) or OSM_TO_COVER.get(
            f"natural={natural}"
        )

        if cover and cover not in covers:
            covers.append(cover)

    return covers


def landcover_polygon_zone(
    lat: float,
    lon: float,
    radius_m: int = 8000,
) -> dict | None:
    """Polygon-зона покрова из OSM landuse (сетевой путь).

    Возвращает None при недоступности Overpass (деградирует в
    оффлайн band-зону на уровне вызывающего кода).
    """

    elements = _overpass_landuse(lat, lon, radius_m)

    if not elements:
        return None

    covers = osm_covers(elements)

    if not covers:
        return None

    coords: list[list[float]] = []

    for el in elements:
        center = el.get("center")
        if center and center.get("lat") is not None:
            coords.append([center["lon"], center["lat"]])

    if len(coords) < 3:
        return None

    lons = [c[0] for c in coords]
    lats = [c[1] for c in coords]
    ring = [
        [min(lons), min(lats)],
        [max(lons), min(lats)],
        [max(lons), max(lats)],
        [min(lons), max(lats)],
        [min(lons), min(lats)],
    ]

    return {
        "kind": "polygon",
        "geometry": {"type": "Polygon", "coordinates": [ring]},
        "time_window": None,
        "confidence": 0.6,
        "source_table": "overpass:landuse",
        "hard": False,
        "label": f"Покров OSM: {', '.join(covers)}",
        "implies": {"notes": ", ".join(covers)},
        "covers": covers,
    }


__all__ = [
    "COVER_BANDS",
    "covers_from_labels",
    "covers_from_metrics",
    "landcover_zone",
    "osm_covers",
    "landcover_polygon_zone",
]
