"""Слои OpenStreetMap и локальные координаты.

Внутренний формат слоёв — словарь {класс: [геометрия, ...]}, где
геометрия — список точек (lon, lat). Классы: road, river, forest,
field, water. Этого достаточно для BEV-матчинга; теги OSM
переводятся в классы здесь, чтобы matcher не знал про OSM.

Загрузка поддерживает два источника:
- GeoJSON FeatureCollection (выгрузка osmium/Overpass);
- Overpass JSON с геометрией (`out geom`).

Сеть модуль не вызывает: выгрузка готовится заранее и кэшируется.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

EARTH_M_PER_DEG_LAT = 110540.0
EARTH_M_PER_DEG_LON = 111320.0

ROAD_HIGHWAYS = {
    "motorway",
    "trunk",
    "primary",
    "secondary",
    "tertiary",
    "unclassified",
    "residential",
    "service",
    "track",
    "path",
    "footway",
    "cycleway",
    "bridleway",
}

RIVER_WATERWAYS = {"river", "stream", "canal", "drain"}


def lonlat_to_local(
    lon: float,
    lat: float,
    origin: tuple[float, float],
) -> tuple[float, float]:
    """lon/lat → локальные метры (X — восток, Y — север)."""

    lon0, lat0 = origin
    scale = math.cos(math.radians(lat0))

    x = (float(lon) - lon0) * EARTH_M_PER_DEG_LON * scale
    y = (float(lat) - lat0) * EARTH_M_PER_DEG_LAT

    return x, y


def local_to_lonlat(
    x: float,
    y: float,
    origin: tuple[float, float],
) -> tuple[float, float]:
    """Локальные метры → lon/lat."""

    lon0, lat0 = origin
    scale = math.cos(math.radians(lat0))

    lon = lon0 + float(x) / (EARTH_M_PER_DEG_LON * scale)
    lat = lat0 + float(y) / EARTH_M_PER_DEG_LAT

    return lon, lat


def layers_from_file(path: str | Path) -> dict[str, list[list[tuple[float, float]]]]:
    """Прочитать GeoJSON или Overpass JSON."""

    payload = json.loads(Path(path).read_text(encoding="utf-8"))

    return layers_from_payload(payload)


def layers_from_payload(payload: Any) -> dict[str, list[list[tuple[float, float]]]]:
    """Разобрать GeoJSON или Overpass JSON в слои."""

    if not isinstance(payload, dict):
        return {}

    if payload.get("type") == "FeatureCollection":
        return layers_from_geojson(payload)

    if "elements" in payload:
        return layers_from_overpass(payload)

    return {}


def layers_from_geojson(payload: dict) -> dict[str, list[list[tuple[float, float]]]]:
    """FeatureCollection → слои."""

    layers: dict[str, list[list[tuple[float, float]]]] = {}

    for feature in payload.get("features") or []:
        if not isinstance(feature, dict):
            continue

        kind = _classify(feature.get("properties") or {})
        geometry = feature.get("geometry") or {}

        if not kind:
            continue

        for line in _geometry_lines(geometry):
            if len(line) >= 2:
                layers.setdefault(kind, []).append(line)

    return layers


def layers_from_overpass(payload: dict) -> dict[str, list[list[tuple[float, float]]]]:
    """Overpass JSON (`out geom`) → слои."""

    layers: dict[str, list[list[tuple[float, float]]]] = {}

    for element in payload.get("elements") or []:
        if not isinstance(element, dict):
            continue

        tags = element.get("tags") or {}
        kind = _classify(tags)

        if not kind:
            continue

        geometry = element.get("geometry") or []

        line = [
            (float(point["lon"]), float(point["lat"]))
            for point in geometry
            if isinstance(point, dict)
            and "lon" in point
            and "lat" in point
        ]

        if len(line) >= 2:
            layers.setdefault(kind, []).append(line)

    return layers


def layers_bbox(
    layers: dict[str, list[list[tuple[float, float]]]],
) -> tuple[float, float, float, float] | None:
    """Габарит слоёв в lon/lat."""

    lons: list[float] = []
    lats: list[float] = []

    for lines in layers.values():
        for line in lines:
            for lon, lat in line:
                lons.append(float(lon))
                lats.append(float(lat))

    if not lons:
        return None

    return min(lons), min(lats), max(lons), max(lats)


def tile_layers(
    layers: dict[str, list[list[tuple[float, float]]]],
    origin: tuple[float, float],
    tile_m: float = 2000.0,
    max_tiles: int = 20000,
) -> list[dict]:
    """Разложить слои по тайлам tile_m × tile_m.

    Объект попадает в каждый тайл, чей габарит он пересекает.
    Геометрия не обрезается: matcher растеризует её в пределах
    тайла и сам отбрасывает выход за границу.
    """

    if tile_m <= 0:
        raise ValueError("tile_m должен быть положительным")

    tiles: dict[tuple[int, int], dict] = {}

    for kind, lines in layers.items():
        for line in lines:
            if len(line) < 2:
                continue

            points = [
                lonlat_to_local(lon, lat, origin)
                for lon, lat in line
            ]

            xs = [point[0] for point in points]
            ys = [point[1] for point in points]
            min_x, max_x = min(xs), max(xs)
            min_y, max_y = min(ys), max(ys)

            first_ix = math.floor(min_x / tile_m)
            last_ix = math.floor(max_x / tile_m)
            first_iy = math.floor(min_y / tile_m)
            last_iy = math.floor(max_y / tile_m)

            for ix in range(first_ix, last_ix + 1):
                for iy in range(first_iy, last_iy + 1):
                    key = (ix, iy)

                    if key not in tiles:
                        if len(tiles) >= max_tiles:
                            break

                        tiles[key] = {
                            "key": key,
                            "bbox": (
                                ix * tile_m,
                                iy * tile_m,
                                (ix + 1) * tile_m,
                                (iy + 1) * tile_m,
                            ),
                            "layers": {},
                        }

                    tiles[key]["layers"].setdefault(kind, []).append(line)

    return sorted(tiles.values(), key=lambda tile: tile["key"])


def tile_center(
    key: tuple[int, int],
    origin: tuple[float, float],
    tile_m: float,
) -> tuple[float, float]:
    """Центр тайла в lon/lat."""

    x = (key[0] + 0.5) * tile_m
    y = (key[1] + 0.5) * tile_m

    return local_to_lonlat(x, y, origin)


def _classify(tags: dict) -> str | None:
    """Теги OSM → класс слоя."""

    # Наш индекс пишет готовый класс в поле kind — читаем его первым,
    # чтобы GeoJSON можно было собирать без полного набора тегов.
    explicit = str(tags.get("kind") or "")

    if explicit in {"road", "river", "forest", "field", "water"}:
        return explicit

    highway = str(tags.get("highway") or "")

    if highway in ROAD_HIGHWAYS:
        return "road"

    waterway = str(tags.get("waterway") or "")

    if waterway in RIVER_WATERWAYS:
        return "river"

    natural = str(tags.get("natural") or "")
    landuse = str(tags.get("landuse") or "")

    if natural in {"wood"} or landuse in {"forest"}:
        return "forest"

    if landuse in {"farmland", "meadow", "grass", "orchard", "vineyard"}:
        return "field"

    if natural in {"water"} or landuse in {"reservoir", "basin"}:
        return "water"

    return None


def _geometry_lines(geometry: dict) -> list[list[tuple[float, float]]]:
    """Геометрия GeoJSON → список линий/колец."""

    kind = geometry.get("type")
    coordinates = geometry.get("coordinates")

    if not coordinates:
        return []

    if kind == "LineString":
        return [_coords(coordinates)]

    if kind == "MultiLineString":
        return [_coords(item) for item in coordinates]

    if kind == "Polygon":
        return [_coords(ring) for ring in coordinates]

    if kind == "MultiPolygon":
        return [
            _coords(ring)
            for polygon in coordinates
            for ring in polygon
        ]

    return []


def _coords(values) -> list[tuple[float, float]]:
    result: list[tuple[float, float]] = []

    for item in values or []:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue

        try:
            result.append((float(item[0]), float(item[1])))
        except (TypeError, ValueError):
            continue

    return result


__all__ = [
    "layers_bbox",
    "layers_from_file",
    "layers_from_geojson",
    "layers_from_overpass",
    "layers_from_payload",
    "local_to_lonlat",
    "lonlat_to_local",
    "tile_center",
    "tile_layers",
]
