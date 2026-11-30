"""Гео-утилиты стадии привязки к карте.

Область поиска живёт в одном формате: ``[west, south, east, north]``
в градусах. Все вычисления — плоская аппроксимация на малых расстояниях
(для области поиска в десятки километров этого достаточно) и никогда
не падают на мусорном вводе: некорректный bbox отдаётся как None.

Модуль не ходит в сеть и не знает про стадии пайплайна.
"""

from __future__ import annotations

import math


# Один градус широты ≈ 111.32 км. Долгота зависит от широты.
KM_PER_DEGREE_LAT = 111.32

MIN_LAT = -85.0
MAX_LAT = 85.0
MIN_LON = -180.0
MAX_LON = 180.0


def number(value, default: float | None = None) -> float | None:
    """Число или default (NaN/inf/строка-не-число отбрасываются)."""

    try:
        result = float(value)

    except (TypeError, ValueError):
        return default

    return result if math.isfinite(result) else default


def deg_lat_to_km(value: float) -> float:
    return abs(float(value)) * KM_PER_DEGREE_LAT


def km_to_deg_lat(value: float) -> float:
    return abs(float(value)) / KM_PER_DEGREE_LAT


def km_to_deg_lon(value: float, latitude: float) -> float:
    """Градусы долготы для расстояния на данной широте."""

    factor = math.cos(math.radians(float(latitude)))

    if factor < 0.05:
        # У полюсов долгота бессмысленна: ограничиваем весь круг.
        return 180.0

    return abs(float(value)) / (KM_PER_DEGREE_LAT * factor)


def is_valid_bbox(bbox) -> bool:
    return bbox_of(bbox) is not None


def bbox_of(value) -> list[float] | None:
    """Привести что угодно к корректному [w, s, e, n] или None.

    Принимаются bbox-списки, dict {"bbox": [...]}, пары широт
    {"lat_min","lat_max"} и полосы [lat_min, lat_max] (для них
    долгота берётся всей ширины карты).
    """

    if isinstance(value, dict):
        for key in ("bbox", "bounds", "extent"):
            bbox = bbox_of(value.get(key))

            if bbox:
                return bbox

        latitude = _band(value.get("lat_min"), value.get("lat_max"))

        if latitude:
            return [-180.0, latitude[0], 180.0, latitude[1]]

        return None

    if not isinstance(value, (list, tuple)) or len(value) < 2:
        return None

    values = [number(item) for item in value[:4]]

    if any(item is None for item in values):
        return None

    if len(values) == 2 or values[2:] == [None, None]:
        latitude = _band(values[0], values[1])

        if not latitude:
            return None

        return [-180.0, latitude[0], 180.0, latitude[1]]

    if len(values) != 4:
        return None

    west, south, east, north = values

    if west > east:
        west, east = east, west

    if south > north:
        south, north = north, south

    if not (-90.0 <= south <= 90.0 and -90.0 <= north <= 90.0):
        return None

    if not (-180.0 <= west <= 180.0 and -180.0 <= east <= 180.0):
        return None

    return [
        round(west, 6),
        round(max(south, MIN_LAT), 6),
        round(east, 6),
        round(min(north, MAX_LAT), 6),
    ]


def _band(low, high) -> list[float] | None:
    low = number(low)
    high = number(high)

    if low is None or high is None:
        return None

    low = max(-90.0, min(90.0, low))
    high = max(-90.0, min(90.0, high))

    if low > high:
        low, high = high, low

    return [round(low, 6), round(high, 6)]


def latitude_band(bbox) -> list[float] | None:
    """Полоса широт [lat_min, lat_max] по bbox или паре чисел."""

    bbox = bbox_of(bbox)

    return [bbox[1], bbox[3]] if bbox else None


def center_of(bbox) -> tuple[float, float] | None:
    """(lat, lon) — центр bbox."""

    bbox = bbox_of(bbox)

    if not bbox:
        return None

    return (
        round((bbox[1] + bbox[3]) / 2.0, 6),
        round((bbox[0] + bbox[2]) / 2.0, 6),
    )


def bbox_from_point(
    latitude,
    longitude,
    radius_km: float,
) -> list[float] | None:
    """Квадрат вокруг точки по радиусу в километрах."""

    latitude = number(latitude)
    longitude = number(longitude)
    radius_km = number(radius_km)

    if latitude is None or longitude is None:
        return None

    if radius_km is None or radius_km <= 0:
        radius_km = 1.0

    if abs(latitude) > 90.0 or abs(longitude) > 180.0:
        return None

    delta_lat = km_to_deg_lat(radius_km)
    delta_lon = km_to_deg_lon(radius_km, latitude)

    return [
        round(max(longitude - delta_lon, MIN_LON), 6),
        round(max(latitude - delta_lat, MIN_LAT), 6),
        round(min(longitude + delta_lon, MAX_LON), 6),
        round(min(latitude + delta_lat, MAX_LAT), 6),
    ]


def intersect(left, right) -> list[float] | None:
    """Пересечение двух bbox; None — если области не соприкасаются."""

    left = bbox_of(left)
    right = bbox_of(right)

    if not left or not right:
        return None

    west = max(left[0], right[0])
    south = max(left[1], right[1])
    east = min(left[2], right[2])
    north = min(left[3], right[3])

    if west > east or south > north:
        return None

    return [round(west, 6), round(south, 6), round(east, 6), round(north, 6)]


def union(items) -> list[float] | None:
    """Объединение списка bbox (минимальная охватывающая рамка)."""

    boxes = [bbox_of(item) for item in (items or [])]
    boxes = [item for item in boxes if item]

    if not boxes:
        return None

    return [
        round(min(item[0] for item in boxes), 6),
        round(min(item[1] for item in boxes), 6),
        round(max(item[2] for item in boxes), 6),
        round(max(item[3] for item in boxes), 6),
    ]


def area_km2(bbox) -> float:
    """Площадь bbox в км² (плоская аппроксимация по средней широте)."""

    bbox = bbox_of(bbox)

    if not bbox:
        return 0.0

    height = deg_lat_to_km(bbox[3] - bbox[1])
    middle = (bbox[1] + bbox[3]) / 2.0
    width = deg_lat_to_km(bbox[2] - bbox[0]) * math.cos(
        math.radians(middle)
    )

    return round(max(0.0, width * height), 3)


def max_side_km(bbox) -> float:
    """Наибольшая сторона bbox в км — критерий «точка или область»."""

    bbox = bbox_of(bbox)

    if not bbox:
        return 0.0

    height = deg_lat_to_km(bbox[3] - bbox[1])
    middle = (bbox[1] + bbox[3]) / 2.0
    width = deg_lat_to_km(bbox[2] - bbox[0]) * math.cos(
        math.radians(middle)
    )

    return round(max(width, height), 3)


def distance_km(first, second) -> float | None:
    """Расстояние между (lat, lon) по гаверсинусу, км."""

    lat1 = number(first[0]) if first else None
    lon1 = number(first[1]) if first else None
    lat2 = number(second[0]) if second else None
    lon2 = number(second[1]) if second else None

    if None in (lat1, lon1, lat2, lon2):
        return None

    if not (-90.0 <= lat1 <= 90.0 and -90.0 <= lat2 <= 90.0):
        return None

    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)

    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2.0) ** 2
    )

    return round(6371.0 * 2.0 * math.asin(min(1.0, math.sqrt(a))), 3)


def polygon_ring(bbox) -> list[list[float]]:
    """Замкнутое кольцо GeoJSON [lon, lat] для полигона области."""

    bbox = bbox_of(bbox)

    if not bbox:
        return []

    west, south, east, north = bbox

    return [
        [west, south],
        [east, south],
        [east, north],
        [west, north],
        [west, south],
    ]


def fit_bbox(bbox, limit_km: float) -> list[float] | None:
    """Уменьшить bbox до сторон не больше limit_km, сохраняя центр."""

    bbox = bbox_of(bbox)

    if not bbox or limit_km <= 0:
        return bbox

    side = max_side_km(bbox)

    if side <= limit_km:
        return bbox

    latitude, longitude = center_of(bbox) or (0.0, 0.0)
    ratio = limit_km / side
    half_lat = km_to_deg_lat(deg_lat_to_km(bbox[3] - bbox[1]) / 2.0 * ratio)
    half_lon = (bbox[2] - bbox[0]) / 2.0 * ratio

    return [
        round(max(longitude - half_lon, MIN_LON), 6),
        round(max(latitude - half_lat, MIN_LAT), 6),
        round(min(longitude + half_lon, MAX_LON), 6),
        round(min(latitude + half_lat, MAX_LAT), 6),
    ]


__all__ = [
    "KM_PER_DEGREE_LAT",
    "area_km2",
    "bbox_from_point",
    "bbox_of",
    "center_of",
    "deg_lat_to_km",
    "distance_km",
    "fit_bbox",
    "intersect",
    "is_valid_bbox",
    "km_to_deg_lat",
    "km_to_deg_lon",
    "latitude_band",
    "max_side_km",
    "number",
    "polygon_ring",
    "union",
]
