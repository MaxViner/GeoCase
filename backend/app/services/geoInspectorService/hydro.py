"""4.4 Водная сеть: Overpass-гидрография → зона.

Запрашивает waterway, natural=water, bridge в окрестности
видимого экрана или bbox гипотезы, пересекает с маской воды
из сцены и возвращает zone-улику.
"""

from __future__ import annotations

import math
import re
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

# Целевой класс реки для кейса 5: 30–40 м. Это поисковый диапазон,
# а не измерение; ширина из OSM-тега/полигона проверяется на
# пересечение с ним.
RIVER_WIDTH_TARGET_M = (30.0, 40.0)

# Радиус поиска рек вокруг опорной точки.
RIVER_SEARCH_RADIUS_M = 12000

# Параллельная тропинка: насколько далеко от реки и под каким углом.
PARALLEL_PATH_MAX_M = 150.0
PARALLEL_PATH_MIN_M = 40.0
PARALLEL_ANGLE_DEG = 40.0

# Минимальный буфер вокруг реки (метры): зона поиска, а не русло.
RIVER_BUFFER_MIN_M = 60.0

_RIVER_WATERWAY = {"river", "canal", "riverbank"}
_STREAM_WATERWAY = {"stream"}
_PATH_HIGHWAY = {"path", "track", "footway", "bridleway", "cycleway"}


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


def _overpass_river_network(
    lat: float,
    lon: float,
    radius_m: int,
) -> list[dict]:
    """Запросить реки, водные полигоны и тропы вокруг точки.

    Возвращает внутренние фичи с координатами и тегами. Сеть
    недоступна — пустой список (канал молчит).
    """

    query = (
        "[out:json][timeout:{timeout}];\n"
        "(\n"
        '  way(around:{radius},{lat},{lon})[waterway~"^(river|stream|canal|riverbank)$"];\n'
        '  way(around:{radius},{lat},{lon})[natural=water][water~"^(river|canal)$"];\n'
        '  way(around:{radius},{lat},{lon})[highway~"^(path|track|footway|bridleway)$"];\n'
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

    result: list[dict] = []

    for el in payload.get("elements") or []:
        if not isinstance(el, dict) or el.get("type") != "way":
            continue

        tags = el.get("tags") or {}
        raw = el.get("geometry") or []
        coords = [
            [float(pt["lon"]), float(pt["lat"])]
            for pt in raw
            if isinstance(pt, dict)
            and pt.get("lon") is not None
            and pt.get("lat") is not None
        ]

        if len(coords) < 2:
            continue

        closed = (
            len(coords) >= 4
            and coords[0][0] == coords[-1][0]
            and coords[0][1] == coords[-1][1]
        )
        is_path = str(tags.get("highway") or "") in _PATH_HIGHWAY
        is_polygon = closed and not is_path

        result.append({
            "osm_type": "way",
            "osm_id": el.get("id"),
            "tags": dict(tags),
            "coords": coords,
            "is_path": is_path,
            "geometry": {
                "type": "Polygon" if is_polygon else "LineString",
                "coordinates": [coords] if is_polygon else coords,
            },
        })

    return result


def _parse_width_tag(value) -> tuple[float, float] | None:
    """Разобрать OSM ``width``: «35», «30-40», «30 м», «0.03 km»."""

    if value is None:
        return None

    text = str(value).casefold().replace(",", ".")
    numbers = re.findall(r"\d+(?:\.\d+)?", text)

    if not numbers:
        return None

    values = [float(item) for item in numbers]

    if "km" in text or "км" in text:
        values = [item * 1000.0 for item in values]

    if len(values) >= 2:
        return (min(values[0], values[1]), max(values[0], values[1]))

    return (values[0], values[0])


def _distance_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    return _haversine_km(lat1, lon1, lat2, lon2) * 1000.0


def _polygon_width_m(geometry: dict) -> float | None:
    """Оценка ширины вытянутого водного полигона (короткая сторона)."""

    try:
        from shapely.geometry import shape
    except ImportError:
        return None

    try:
        polygon = shape(geometry)
    except (TypeError, ValueError):
        return None

    if polygon.is_empty or not polygon.is_valid:
        return None

    rect = polygon.minimum_rotated_rectangle
    coords = list(rect.exterior.coords)

    if len(coords) < 4:
        return None

    lengths = [
        _distance_m(
            coords[index][0],
            coords[index][1],
            coords[index + 1][0],
            coords[index + 1][1],
        )
        for index in range(3)
    ]

    lengths = [item for item in lengths if item > 0]

    return min(lengths) if lengths else None


def _feature_width(feature: dict) -> tuple[float, float, str] | None:
    """Ширина реки: тег width, затем полигон; иначе None."""

    parsed = _parse_width_tag((feature.get("tags") or {}).get("width"))

    if parsed:
        return (parsed[0], parsed[1], "osm_tag")

    geometry = feature.get("geometry") or {}

    if geometry.get("type") == "Polygon":
        width = _polygon_width_m(geometry)

        if width:
            return (round(width * 0.8, 1), round(width * 1.2, 1), "osm_polygon")

    return None


def _is_river(feature: dict) -> bool:
    tags = feature.get("tags") or {}
    waterway = str(tags.get("waterway") or "")
    water = str(tags.get("water") or "")
    natural = str(tags.get("natural") or "")

    if waterway in _RIVER_WATERWAY:
        return True

    if waterway in _STREAM_WATERWAY:
        # Ручей становится рекой только при явной ширине в теге.
        return _parse_width_tag(tags.get("width")) is not None

    return natural == "water" and water in ("river", "canal")


def _overlaps(
    width: tuple[float, float] | None,
    target: tuple[float, float],
) -> bool:
    if width is None:
        return False

    return width[0] <= target[1] and width[1] >= target[0]


def _match_quality(
    width: tuple[float, float, str] | None,
    target: tuple[float, float],
) -> str | None:
    """``width`` — попадание в диапазон, ``class`` — река без ширины."""

    if width is not None and _overlaps(width[:2], target):
        return "width"

    if width is None:
        return "class"

    return None


def _buffer_geometry(feature: dict, width, target) -> tuple[dict | None, float]:
    """Полигон-зона вокруг реки: русло + буфер поиска."""

    try:
        from shapely.geometry import mapping, shape
    except ImportError:
        return (None, 0.0)

    geometry = feature.get("geometry") or {}

    try:
        base = shape(geometry)
    except (TypeError, ValueError):
        return (None, 0.0)

    if base.is_empty:
        return (None, 0.0)

    width_high = width[1] if width else target[1]
    buffer_m = max(RIVER_BUFFER_MIN_M, width_high / 2.0 + 50.0)
    buffer_deg = buffer_m / 111319.5

    try:
        buffered = base.buffer(buffer_deg)
    except Exception:
        return (None, 0.0)

    if buffered.is_empty:
        return (None, 0.0)

    return (mapping(buffered), buffer_m)


def _azimuth(first, second) -> float:
    lon1, lat1 = first
    lon2, lat2 = second
    middle = math.radians((lat1 + lat2) / 2.0)
    dx = (lon2 - lon1) * math.cos(middle)
    dy = lat2 - lat1

    return math.degrees(math.atan2(dx, dy)) % 180.0


def _dominant_azimuth(geometry) -> float | None:
    try:
        from shapely.geometry import LineString
    except ImportError:
        return None

    if geometry.is_empty:
        return None

    if isinstance(geometry, LineString):
        coords = list(geometry.coords)

        if len(coords) >= 2:
            return _azimuth(coords[0], coords[-1])

        return None

    # Полигон: длинная сторона минимального прямоугольника.
    rect = geometry.minimum_rotated_rectangle
    coords = list(rect.exterior.coords)

    if len(coords) < 4:
        return None

    edges = [
        (coords[index], coords[index + 1])
        for index in range(3)
    ]
    edges.sort(
        key=lambda edge: _distance_m(
            edge[0][0], edge[0][1], edge[1][0], edge[1][1]
        ),
        reverse=True,
    )

    return _azimuth(edges[0][0], edges[0][1]) if edges else None


def _parallel_path(
    path_feature: dict,
    river_geometry: dict,
) -> tuple[bool, float | None, float | None]:
    """Тропа рядом с рекой и примерно вдоль неё."""

    try:
        from shapely.geometry import shape
    except ImportError:
        return (False, None, None)

    try:
        path = shape(path_feature.get("geometry") or {})
        river = shape(river_geometry)
    except (TypeError, ValueError):
        return (False, None, None)

    if path.is_empty or river.is_empty:
        return (False, None, None)

    distance_m = path.distance(river) * 111319.5

    if distance_m > PARALLEL_PATH_MAX_M:
        return (False, distance_m, None)

    length_m = path.length * 111319.5

    if length_m < PARALLEL_PATH_MIN_M:
        return (False, distance_m, None)

    path_azimuth = _dominant_azimuth(path)
    river_azimuth = _dominant_azimuth(river)
    angle = None

    if path_azimuth is not None and river_azimuth is not None:
        angle = abs(path_azimuth - river_azimuth)
        angle = min(angle, 180.0 - angle)

        if angle > PARALLEL_ANGLE_DEG:
            return (False, distance_m, angle)

    return (True, distance_m, angle)


def _intersection(zone_geometry: dict, other: dict) -> dict | None:
    try:
        from shapely.geometry import mapping, shape
    except ImportError:
        return None

    try:
        left = shape(zone_geometry)
        right = shape(other)
    except (TypeError, ValueError):
        return None

    if left.is_empty or right.is_empty:
        return None

    try:
        result = left.intersection(right)
    except Exception:
        return None

    if result.is_empty:
        return None

    return mapping(result)


def river_zones(
    lat: float,
    lon: float,
    radius_m: int = RIVER_SEARCH_RADIUS_M,
    *,
    target_width_m: tuple[float, float] = RIVER_WIDTH_TARGET_M,
    parallel_path: bool = False,
    zone_geometry: dict | None = None,
) -> dict | None:
    """Найти реки нужной ширины и зоны вокруг них.

    ``target_width_m`` — поисковый диапазон (не измерение). Ширина
    берётся из OSM-тега ``width`` или оценивается по водному
    полигону; река без ширины попадает как класс ``river`` с
    пометкой ``match="class"``.

    Возвращает ``None``, если Overpass недоступен или ничего не
    найдено. Иначе — зоны, GeoJSON-слои и список рек.
    """

    features = _overpass_river_network(lat, lon, radius_m)

    if not features:
        return None

    target = (
        min(float(target_width_m[0]), float(target_width_m[1])),
        max(float(target_width_m[0]), float(target_width_m[1])),
    )

    rivers: list[dict] = []
    zones: list[dict] = []
    layers: list[dict] = []
    intersections: list[dict] = []
    paths: list[dict] = []
    seen: set = set()

    path_features = [item for item in features if item["is_path"]]
    river_features = [item for item in features if not item["is_path"]]

    for feature in river_features:
        if not _is_river(feature):
            continue

        osm_id = feature.get("osm_id")
        key = (feature.get("osm_type"), osm_id)

        if key in seen:
            continue

        width = _feature_width(feature)
        match = _match_quality(width, target)

        if not match:
            continue

        seen.add(key)

        zone_geometry_value, buffer_m = _buffer_geometry(feature, width, target)

        if zone_geometry_value is None:
            continue

        tags = feature.get("tags") or {}
        name = tags.get("name")
        waterway = tags.get("waterway") or tags.get("water") or "river"

        parallel = False
        parallel_distance = None
        parallel_angle = None

        for path in path_features:
            ok, distance_m, angle = _parallel_path(
                path,
                feature["geometry"],
            )

            if not ok:
                continue

            parallel = True
            parallel_distance = distance_m
            parallel_angle = angle
            path_tags = path.get("tags") or {}
            paths.append({
                "type": "Feature",
                "geometry": path["geometry"],
                "properties": {
                    "layer": "river_path",
                    "river_id": f"river:{osm_id}",
                    "name": path_tags.get("name"),
                    "highway": path_tags.get("highway"),
                    "distance_m": round(distance_m, 1) if distance_m else None,
                    "angle_deg": round(angle, 1) if angle is not None else None,
                    "parallel": True,
                },
            })

            break

        confidence = 0.85 if match == "width" else 0.5

        if width and width[2] == "osm_polygon":
            confidence = min(confidence, 0.65)

        if parallel:
            confidence = min(1.0, confidence + 0.05)

        bbox: dict = {}

        try:
            from shapely.geometry import shape as _shape

            _bounds = _shape(zone_geometry_value).bounds
            bbox = {
                "lon_min": _bounds[0],
                "lat_min": _bounds[1],
                "lon_max": _bounds[2],
                "lat_max": _bounds[3],
            }
        except Exception:
            bbox = {}

        zone = {
            "id": f"river:{osm_id}",
            "kind": "polygon",
            "geometry": zone_geometry_value,
            "time_window": None,
            "confidence": round(confidence, 2),
            "source_table": "overpass:river",
            "implies": {
                "region": [
                    bbox.get("lat_min"),
                    bbox.get("lat_max"),
                    bbox.get("lon_min"),
                    bbox.get("lon_max"),
                ],
            },
            "hard": False,
            "details": {
                "name": name,
                "waterway": waterway,
                "width_m": [width[0], width[1]] if width else None,
                "width_source": width[2] if width else None,
                "target_width_m": list(target),
                "match": match,
                "buffer_m": round(buffer_m, 1),
                "parallel_path": parallel,
                "parallel_distance_m": (
                    round(parallel_distance, 1)
                    if parallel_distance is not None
                    else None
                ),
                "parallel_angle_deg": (
                    round(parallel_angle, 1)
                    if parallel_angle is not None
                    else None
                ),
            },
        }

        zones.append(zone)
        rivers.append({
            "osm_id": osm_id,
            "name": name,
            "waterway": waterway,
            "width_m": [width[0], width[1]] if width else None,
            "width_source": width[2] if width else None,
            "match": match,
            "parallel_path": parallel,
        })

        layers.append({
            "type": "Feature",
            "geometry": feature["geometry"],
            "properties": {
                "layer": "river",
                "id": f"river:{osm_id}",
                "name": name,
                "waterway": waterway,
                "width_m": [width[0], width[1]] if width else None,
                "width_source": width[2] if width else None,
                "match": match,
            },
        })
        layers.append({
            "type": "Feature",
            "geometry": zone_geometry_value,
            "properties": {
                "layer": "river_zone",
                "id": f"river:{osm_id}",
                "name": name,
                "width_m": [width[0], width[1]] if width else None,
                "width_source": width[2] if width else None,
                "target_width_m": list(target),
                "match": match,
                "parallel_path": parallel,
                "buffer_m": round(buffer_m, 1),
            },
        })

        if isinstance(zone_geometry, dict):
            inter = _intersection(zone_geometry_value, zone_geometry)

            if inter:
                intersections.append(inter)
                layers.append({
                    "type": "Feature",
                    "geometry": inter,
                    "properties": {
                        "layer": "river_intersection",
                        "id": f"river:{osm_id}",
                        "name": name,
                        "width_m": [width[0], width[1]] if width else None,
                    },
                })

    layers.extend(paths)

    return {
        "available": True,
        "target_width_m": list(target),
        "rivers": rivers,
        "zones": zones,
        "features": layers,
        "intersections": intersections,
        "parallel_paths": paths,
        "width_match_count": sum(1 for item in rivers if item["match"] == "width"),
        "parallel_path": any(item["parallel_path"] for item in rivers),
        "radius_m": radius_m,
    }


__all__ = [
    "hydro_zone",
    "bridge_near",
    "river_zones",
    "MIN_WATER_MASK_AREA",
    "MAX_WATER_DISTANCE_M",
    "RIVER_WIDTH_TARGET_M",
    "RIVER_SEARCH_RADIUS_M",
    "PARALLEL_PATH_MAX_M",
    "PARALLEL_ANGLE_DEG",
]
