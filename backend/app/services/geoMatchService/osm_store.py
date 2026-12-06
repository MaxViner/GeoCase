"""Офлайн-индекс OSM: .osm.pbf → GeoJSON-слои.

Прод-режим не ходит в Overpass: выгрузка Тверской области готовится
заранее (Geofabrik + osmium extract) и индексируется один раз.
Индекс хранится GeoJSON-файлом: его же можно открыть в QGIS и
проверить глазами, а layers_from_geojson читает его без pyosmium.

pyosmium импортируется лениво: без него проект продолжает работать
на уже собранном индексе.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from app.services.geoMatchService.osm import (
    RIVER_WATERWAYS,
    ROAD_HIGHWAYS,
    _classify,
    _geometry_lines,
    layers_from_geojson,
)


DEFAULT_CACHE = "osm_tver.geojson"
MAX_WAY_NODES = 4000


def build_index(
    pbf_path: str | Path,
    output_path: str | Path,
    bbox: tuple[float, float, float, float] | None = None,
    progress=None,
) -> dict:
    """Прочитать pbf и сохранить GeoJSON с нужными классами.

    bbox — (min_lon, min_lat, max_lon, max_lat); None — вся выгрузка.
    Возвращает статистику: сколько объектов каждого класса попало.
    """

    try:
        import osmium
    except ImportError as error:
        raise RuntimeError(
            "Нужен pyosmium: pip install osmium. "
            "Либо используйте готовый GeoJSON-индекс."
        ) from error

    pbf = Path(pbf_path)

    if not pbf.is_file():
        raise FileNotFoundError(f"нет файла выгрузки: {pbf}")

    tick = progress or (lambda percent, message=None: None)
    features: list[dict] = []
    counts: dict[str, int] = {}

    class Handler(osmium.SimpleHandler):
        def __init__(self) -> None:
            super().__init__()
            self.seen = 0

        def way(self, way) -> None:
            tags = {tag.k: tag.v for tag in way.tags}
            kind = classify_tags(tags)

            if not kind:
                return

            try:
                coordinates = [
                    (node.lon, node.lat)
                    for node in way.nodes
                ]
            except osmium.InvalidLocationError:
                return

            if len(coordinates) < 2 or len(coordinates) > MAX_WAY_NODES:
                return

            if bbox is not None and not _intersects(coordinates, bbox):
                return

            self.seen += 1

            if self.seen % 5000 == 0:
                tick(
                    0,
                    f"Прочитано объектов: {self.seen}",
                )

            geometry_type = (
                "Polygon"
                if kind in {"forest", "field", "water"}
                and _is_closed(coordinates)
                else "LineString"
            )

            features.append({
                "type": "Feature",
                "properties": {
                    "kind": kind,
                    "highway": tags.get("highway"),
                    "waterway": tags.get("waterway"),
                    "landuse": tags.get("landuse"),
                    "natural": tags.get("natural"),
                    "name": tags.get("name"),
                },
                "geometry": {
                    "type": geometry_type,
                    "coordinates": [
                        [round(lon, 7), round(lat, 7)]
                        for lon, lat in coordinates
                    ],
                },
            })

            counts[kind] = counts.get(kind, 0) + 1

    handler = Handler()
    handler.apply_file(str(pbf), locations=True)

    tick(90, "Сохраняю индекс")

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": features,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    tick(100, "Индекс готов")

    return {
        "path": str(output),
        "features": len(features),
        "counts": counts,
    }


def load_index(
    path: str | Path,
    bbox: tuple[float, float, float, float] | None = None,
) -> dict[str, list[list[tuple[float, float]]]]:
    """Прочитать GeoJSON-индекс в слои matcher.

    bbox — (min_lon, min_lat, max_lon, max_lat). Если задан и есть
    ijson, файл читается потоково: полный индекс Тверской области
    занимает сотни мегабайт, и загружать его целиком в память ради
    одной рабочей зоны не нужно.
    """

    if bbox is None:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))

        return layers_from_geojson(payload)

    try:
        import ijson
    except ImportError:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))

        return layers_from_geojson(payload)

    layers: dict[str, list[list[tuple[float, float]]]] = {}
    min_lon, min_lat, max_lon, max_lat = bbox

    with Path(path).open("rb") as source:
        for feature in ijson.items(source, "features.item"):
            if not isinstance(feature, dict):
                continue

            geometry = feature.get("geometry") or {}

            for line in _geometry_lines(geometry):
                if len(line) < 2:
                    continue

                xs = [point[0] for point in line]
                ys = [point[1] for point in line]

                if (
                    max(xs) < min_lon
                    or min(xs) > max_lon
                    or max(ys) < min_lat
                    or min(ys) > max_lat
                ):
                    continue

                kind = _classify(feature.get("properties") or {})

                if kind:
                    layers.setdefault(kind, []).append(line)

    return layers


def classify_tags(tags: dict) -> str | None:
    """Теги OSM → класс слоя (та же логика, что в osm.py)."""

    if str(tags.get("highway") or "") in ROAD_HIGHWAYS:
        return "road"

    if str(tags.get("waterway") or "") in RIVER_WATERWAYS:
        return "river"

    natural = str(tags.get("natural") or "")
    landuse = str(tags.get("landuse") or "")

    if natural == "wood" or landuse == "forest":
        return "forest"

    if landuse in {"farmland", "meadow", "grass", "orchard", "vineyard"}:
        return "field"

    if natural == "water" or landuse in {"reservoir", "basin"}:
        return "water"

    return None


def _is_closed(coordinates: list[tuple[float, float]]) -> bool:
    return (
        len(coordinates) >= 4
        and abs(coordinates[0][0] - coordinates[-1][0]) < 1e-9
        and abs(coordinates[0][1] - coordinates[-1][1]) < 1e-9
    )


def _intersects(
    coordinates: list[tuple[float, float]],
    bbox: tuple[float, float, float, float],
) -> bool:
    """Габарит линии пересекает bbox."""

    min_lon = min(point[0] for point in coordinates)
    max_lon = max(point[0] for point in coordinates)
    min_lat = min(point[1] for point in coordinates)
    max_lat = max(point[1] for point in coordinates)

    return not (
        max_lon < bbox[0]
        or min_lon > bbox[2]
        or max_lat < bbox[1]
        or min_lat > bbox[3]
    )


def bbox_km(
    center: tuple[float, float],
    radius_km: float,
) -> tuple[float, float, float, float]:
    """Квадрат вокруг точки в lon/lat."""

    lon, lat = center
    dlat = radius_km / 110.54
    dlon = radius_km / (111.32 * max(0.1, math.cos(math.radians(lat))))

    return lon - dlon, lat - dlat, lon + dlon, lat + dlat


__all__ = [
    "DEFAULT_CACHE",
    "bbox_km",
    "build_index",
    "classify_tags",
    "load_index",
]
