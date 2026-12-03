"""4.4 Водная сеть: Overpass-гидрография → зона.

Запрашивает waterway, natural=water, bridge в окрестности
видимого экрана или bbox гипотезы, пересекает с маской воды
из сцены и возвращает zone-улику.
"""

from __future__ import annotations

import math
from typing import Any

from app.services.ghostMapService.common.http import HttpError, request_json
from app.config import MAP_SEARCH_OVERPASS_URLS

# Порог площади маски воды: если маска > порога, считаем что вода
# в кадре есть — тогда Overpass-гидрография становится уликой.
MIN_WATER_MASK_AREA = 2.0

# Максимальная дистанция до воды для связи с кадром (метры).
MAX_WATER_DISTANCE_M = 300

# Таймаут Overpass-запроса для гидрографии.
OVERPASS_TIMEOUT = 45


def _overpass_hydro(lat: float, lon: float, radius_m: int) -> list[dict]:
    """Запросить OSM waterway/bridge в окрестности.

    Возвращает список элементов (nodes/ways/relations) с тегами.
    """

    query = (
        "[out:json][timeout:{timeout}];\n"
        "(\n"
        "  way(around:{radius},{lat},{lon})[waterway];\n"
        "  way(around:{radius},{lat},{lon})[natural=water];\n"
        "  node(around:{radius},{lat},{lon})[natural=water];\n"
        "  way(around:{radius},{lat},{lon})[bridge];\n"
        "  node(around:{radius},{lat},{lon})[man_made=bridge];\n"
        ");\n"
        "out center tags geom;\n"
    ).format(lat=lat, lon=lon, radius=radius_m, timeout=OVERPASS_TIMEOUT)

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

    elements = payload.get("elements") or []
    features: list[dict] = []

    for el in elements:
        if not isinstance(el, dict):
            continue
        tags = el.get("tags") or {}
        el_type = el.get("type")

        geometry = None
        if el_type == "node" and el.get("lat") is not None and el.get("lon") is not None:
            geometry = {"type": "Point", "coordinates": [el["lon"], el["lat"]]}
        elif el_type == "way" and el.get("center"):
            geometry = {
                "type": "Point",
                "coordinates": [el["center"]["lon"], el["center"]["lat"]],
            }
        elif el_type == "way" and el.get("geometry"):
            coords = [
                [pt["lon"], pt["lat"]]
                for pt in el["geometry"]
                if isinstance(pt, dict)
                and pt.get("lon") is not None
                and pt.get("lat") is not None
            ]
            if len(coords) >= 2:
                geometry = {"type": "LineString", "coordinates": coords}
            elif len(coords) == 1:
                geometry = {"type": "Point", "coordinates": coords[0]}

        if geometry is None:
            continue

        features.append({
            "type": "Feature",
            "geometry": geometry,
            "properties": {
                "osm_type": el_type,
                "osm_id": el.get("id"),
                "waterway": tags.get("waterway"),
                "natural": tags.get("natural"),
                "bridge": tags.get("bridge") or tags.get("man_made"),
                "name": tags.get("name"),
                "tags": dict(tags),
            },
        })

    return features


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Расстояние между двумя точками (формула гаверсинусов)."""

    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2))
        * math.sin(dlon / 2) ** 2
    )
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _bbox_from_features(features: list[dict]) -> dict | None:
    """Вычислить bounding box из GeoJSON-фич."""

    lons, lats = [], []

    for f in features:
        geom = f.get("geometry") or {}
        if geom.get("type") == "Point":
            coords = geom.get("coordinates", [])
            if len(coords) == 2:
                lons.append(coords[0])
                lats.append(coords[1])
        elif geom.get("type") in ("LineString", "Polygon", "MultiPolygon"):
            for coord_set in _all_coords(geom):
                for c in coord_set:
                    if len(c) >= 2:
                        lons.append(c[0])
                        lats.append(c[1])

    if not lons:
        return None

    return {
        "lon_min": min(lons),
        "lon_max": max(lons),
        "lat_min": min(lats),
        "lat_max": max(lats),
    }


def _all_coords(geom: dict) -> list[list[list[float]]]:
    """Рекурсивно собрать все координатные массивы из GeoJSON."""

    if geom.get("type") in ("Point",):
        c = geom.get("coordinates", [])
        if isinstance(c, list) and len(c) >= 2:
            return [c]
        return []

    if geom.get("type") in ("LineString", "Polygon"):
        c = geom.get("coordinates", [])
        return [c] if isinstance(c, list) else []

    if geom.get("type") == "MultiPolygon":
        results = []
        for poly in geom.get("coordinates", []):
            if isinstance(poly, list):
                results.extend(_all_coords({"type": "Polygon", "coordinates": poly}))
        return results

    return []


def _classify_water(features: list[dict]) -> dict:
    """Классифицировать гидрографию: река, ручей, озеро, пруд, мост."""

    waterways = set()
    bridges = 0
    names: list[str] = []

    for f in features:
        props = f.get("properties") or {}
        ww = props.get("waterway")
        if ww:
            waterways.add(ww)
        if props.get("bridge"):
            bridges += 1
        name = props.get("name")
        if name:
            names.append(name)

    kinds: list[str] = []
    for ww in waterways:
        if ww == "river":
            kinds.append("река")
        elif ww == "stream":
            kinds.append("ручей")
        elif ww == "ditch":
            kinds.append("канавa")
        elif ww == "drain":
            kinds.append("дренаж")
        elif ww == "canal":
            kinds.append("канал")
        else:
            kinds.append(f"waterway:{ww}")

    naturals = set()
    for f in features:
        n = f.get("properties", {}).get("natural")
        if n:
            naturals.add(n)
            if n == "water":
                kinds.append("водоём")

    if bridges > 0:
        kinds.append(f"мост(ов):{bridges}")

    return {
        "kinds": kinds,
        "names": names[:5],
        "waterways": sorted(waterways),
        "natural": sorted(naturals),
        "bridge_count": bridges,
    }


def hydro_zone(
    lat: float,
    lon: float,
    radius_m: int = 5000,
    *,
    context: dict | None = None,
) -> dict | None:
    """Получить зону водной сети из Overpass.

    Возвращает zone-улику, если гидрография найдена в окрестности.
    Возвращает None, если Overpass недоступен или ничего не найдено.
    """

    features = _overpass_hydro(lat, lon, radius_m)

    if not features:
        return None

    bbox = _bbox_from_features(features)
    if bbox is None:
        return None

    classif = _classify_water(features)

    confidence = 0.5
    if classif["bridge_count"] > 0:
        confidence = 0.7
    if len(classif["waterways"]) >= 2:
        confidence = 0.8
    if context:
        mask_area = context.get("water_mask", 0.0)
        if mask_area >= MIN_WATER_MASK_AREA:
            confidence = min(1.0, confidence + 0.15)

    ring = [
        [bbox["lon_min"], bbox["lat_min"]],
        [bbox["lon_max"], bbox["lat_min"]],
        [bbox["lon_max"], bbox["lat_max"]],
        [bbox["lon_min"], bbox["lat_max"]],
        [bbox["lon_min"], bbox["lat_min"]],
    ]

    return {
        "id": f"hydro:{lat:.4f},{lon:.4f}",
        "kind": "polygon",
        "geometry": {"type": "Polygon", "coordinates": [ring]},
        "time_window": None,
        "confidence": round(confidence, 2),
        "source_table": "overpass:hydro",
        "implies": {
            "region": [
                bbox["lat_min"],
                bbox["lat_max"],
                bbox["lon_min"],
                bbox["lon_max"],
            ],
        },
        "hard": False,
        "details": {
            "lat": lat,
            "lon": lon,
            "radius_m": radius_m,
            "feature_count": len(features),
            "classif": classif,
        },
    }


def bridge_near(
    lat: float,
    lon: float,
    radius_m: int = 3000,
) -> dict | None:
    """Найти мосты рядом.

    Возвращает zone-улику kind=point для каждого моста.
    """

    features = _overpass_hydro(lat, lon, radius_m)
    bridges = [
        f for f in features
        if (f.get("properties") or {}).get("bridge")
    ]

    if not bridges:
        return None

    points = []
    for b in bridges:
        geom = b.get("geometry") or {}
        if geom.get("type") == "Point":
            coords = geom.get("coordinates", [])
            if len(coords) == 2:
                props = b.get("properties") or {}
                points.append({
                    "id": f"bridge:{b['properties']['osm_id']}",
                    "kind": "point",
                    "geometry": {
                        "lat": coords[1],
                        "lon": coords[0],
                    },
                    "confidence": 0.8,
                    "source_table": "overpass:bridge",
                    "implies": {
                        "region": [
                            coords[1] - 0.001,
                            coords[1] + 0.001,
                            coords[0] - 0.001,
                            coords[0] + 0.001,
                        ],
                    },
                    "hard": False,
                    "details": {
                        "name": props.get("name"),
                        "bridge": props.get("bridge"),
                    },
                })

    return {"bridges": points} if points else None


__all__ = [
    "hydro_zone",
    "bridge_near",
    "MIN_WATER_MASK_AREA",
    "MAX_WATER_DISTANCE_M",
]
