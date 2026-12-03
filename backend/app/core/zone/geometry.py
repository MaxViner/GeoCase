"""Геометрические операции над зонами (shapely, WGS84).

Зона в ``band`` без долготы — это широтная полоса. Для пересечения
она превращается в прямоугольник в пределах контекста (долготы
региона/страны), иначе — в глобальную полосу. Это сохраняет старую
семантику полос, но позволяет пересекать их с полигонами.

Дополнительно: кривые (фено/солнце) с временным окном — при наличии
контекстной даты кривая сужается или отключается, если дата вне окна.
"""

from __future__ import annotations

import math
from datetime import date, datetime

from shapely.geometry import Point, box, mapping, shape
from shapely.ops import nearest_points

LAT_PER_DEG_KM = 111.3195


# ─────────────────────── дата / временные окна ───────────────────────


def parse_date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()

    if isinstance(value, date):
        return value

    text = str(value or "").strip()

    if not text:
        return None

    try:
        return date.fromisoformat(text[:10])

    except ValueError:
        return None


def window_overlap(w1, w2):
    """Доля перекрытия двух временных окон.

    Возвращает ``0.0..1.0``; если любое окно не задано — ``None``
    (сравнивать нечего, окно игнорируется).
    """

    if not w1 or not w2:
        return None

    s1 = parse_date(w1[0])
    e1 = parse_date(w1[1])
    s2 = parse_date(w2[0])
    e2 = parse_date(w2[1])

    if any(item is None for item in (s1, e1, s2, e2)):
        return None

    start = max(s1, s2)
    end = min(e1, e2)

    if start >= end:
        return 0.0

    len1 = max(1, (e1 - s1).days)
    len2 = max(1, (e2 - s2).days)
    overlap = max(1, (end - start).days)

    return min(1.0, overlap / min(len1, len2))


def window_span(w1, w2):
    """Пересечение окон как пару ISO-дат; ``None`` — если пусто/нет данных."""

    if not w1 or not w2:
        return None

    s1 = parse_date(w1[0])
    e1 = parse_date(w1[1])
    s2 = parse_date(w2[0])
    e2 = parse_date(w2[1])

    if any(item is None for item in (s1, e1, s2, e2)):
        return None

    start = max(s1, s2)
    end = min(e1, e2)

    if start >= end:
        return None

    return [start.isoformat(), end.isoformat()]


# ─────────────────────── shape_for (band / point / polygon / curve) ───────────────────────


def _number(value):
    try:
        return float(value)

    except (TypeError, ValueError):
        return None


def context_lon_range(context: dict | None) -> tuple[float, float]:
    """Диапазон долгот контекста: bbox → region[2:4] → весь мир."""

    if not isinstance(context, dict):
        return -180.0, 180.0

    for key in ("bbox", "region_bbox", "prior_bbox"):
        value = context.get(key)

        if isinstance(value, (list, tuple)) and len(value) >= 4:
            lon_min = _number(value[2])
            lon_max = _number(value[3])

            if lon_min is not None and lon_max is not None:
                return min(lon_min, lon_max), max(lon_min, lon_max)

    region = context.get("region")

    if isinstance(region, (list, tuple)) and len(region) >= 4:
        lon_min = _number(region[2])
        lon_max = _number(region[3])

        if lon_min is not None and lon_max is not None:
            return min(lon_min, lon_max), max(lon_min, lon_max)

    return -180.0, 180.0


def band_shape(geometry: dict, context: dict | None = None):
    """Прямоугольник полосы; долгота — из геометрии или контекста."""

    lat_min = _number(geometry.get("lat_min"))
    lat_max = _number(geometry.get("lat_max"))

    if lat_min is None or lat_max is None:
        return None

    lon_min = _number(geometry.get("lon_min"))
    lon_max = _number(geometry.get("lon_max"))

    if lon_min is None or lon_max is None:
        lon_min, lon_max = context_lon_range(context)

    if lon_min > lon_max:
        lon_min, lon_max = lon_max, lon_min

    return box(lon_min, lat_min, lon_max, lat_max)


def point_shape(geometry: dict):
    lat = _number(geometry.get("lat"))
    lon = _number(geometry.get("lon"))

    if lat is None or lon is None:
        return None

    radius_km = _number(geometry.get("radius_km"))
    radius_km = radius_km if radius_km is not None else 5.0
    radius_deg = max(0.001, radius_km / LAT_PER_DEG_KM)

    return Point(lon, lat).buffer(radius_deg)


def curve_shape(
    geometry: dict,
    context: dict | None = None,
    date_value=None,
) -> object | None:
    """Кривая (фено/солнце) → пространственная геометрия.

    Если ``date_value`` известен и попадает вне годового окна
    кривой — возвращает ``None`` (зона не сужает в эту дату).
    Иначе возвращает band/polygon из геометрии.
    """

    family = str(geometry.get("family") or "").casefold()

    # band внутри curve — всегда пространственно активен
    band = geometry.get("band")

    if isinstance(band, dict):
        return band_shape(band, context)

    polygon = geometry.get("polygon")

    if isinstance(polygon, dict):
        try:
            if polygon.get("type") in ("Polygon", "MultiPolygon"):
                result = shape(polygon)
            elif "coordinates" in polygon:
                result = shape({
                    "type": "Polygon",
                    "coordinates": polygon["coordinates"],
                })
            else:
                return None
        except (TypeError, ValueError):
            return None

        return None if result.is_empty else result

    # year_window — годовые рамки кривой (ISO-строки, например
    # "2026-05-01".."2026-05-20"). Проверяем перекрытие с датой.
    year_window = geometry.get("year_window")

    if isinstance(year_window, (list, tuple)) and len(year_window) >= 2:
        target = parse_date(date_value) or (
            parse_date(context.get("created_at"))
            if context
            else None
        )

        if target:
            w_start = parse_date(year_window[0])
            w_end = parse_date(year_window[1])

            if w_start and w_end:
                if not (w_start <= target <= w_end):
                    return None

    # curve только во времени — пространственной зоны нет.
    return None


def shape_for(zone: dict, context: dict | None = None, date=None):
    """Shapely-геометрия зоны или ``None``, если зона без пространства."""

    if not isinstance(zone, dict):
        return None

    kind = str(zone.get("kind") or "").casefold()
    geometry = zone.get("geometry") or {}

    if not isinstance(geometry, dict):
        return None

    if kind == "band":
        return band_shape(geometry, context)

    if kind == "point":
        return point_shape(geometry)

    if kind == "polygon":
        try:
            if geometry.get("type") in ("Polygon", "MultiPolygon"):
                result = shape(geometry)

            elif "coordinates" in geometry:
                result = shape({
                    "type": "Polygon",
                    "coordinates": geometry["coordinates"],
                })

            else:
                return None

        except (TypeError, ValueError):
            return None

        return None if result.is_empty else result

    if kind == "curve":
        return curve_shape(geometry, context, date)

    return None


# ─────────────────────── intersect / area / distance ───────────────────────


def intersect(shapes: list):
    """Последовательное пересечение; ``None`` для пустого списка."""

    result = None

    for item in shapes:
        if item is None or item.is_empty:
            continue

        result = item if result is None else result.intersection(item)

    return result


def area_km2(geometry) -> float:
    """Площадь в км² по локальной равнопромежуточной аппроксимации."""

    if geometry is None or geometry.is_empty:
        return 0.0

    min_x, min_y, max_x, max_y = geometry.bounds
    del min_x, max_x

    middle = math.radians((min_y + max_y) / 2.0)
    scale = LAT_PER_DEG_KM ** 2 * max(0.05, math.cos(middle))

    return abs(geometry.area) * scale


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0088
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)

    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )

    return 2.0 * radius * math.asin(min(1.0, math.sqrt(a)))


def distance_km(lat: float, lon: float, geometry) -> float:
    """Расстояние от точки до ближайшей точки геометрии."""

    if geometry is None or geometry.is_empty:
        return 0.0

    point = Point(lon, lat)
    nearest = nearest_points(point, geometry)[1]

    return haversine_km(lat, lon, nearest.y, nearest.x)


def center_of(geometry) -> tuple[float, float] | None:
    if geometry is None or geometry.is_empty:
        return None

    center = geometry.centroid

    return center.y, center.x


def bbox_of(geometry) -> list[float] | None:
    """bbox в порядке движка: ``[lat_min, lat_max, lon_min, lon_max]``."""

    if geometry is None or geometry.is_empty:
        return None

    min_x, min_y, max_x, max_y = geometry.bounds

    return [min_y, max_y, min_x, max_x]


def geojson(geometry):
    if geometry is None or geometry.is_empty:
        return None

    return mapping(geometry)


__all__ = [
    "LAT_PER_DEG_KM",
    "area_km2",
    "band_shape",
    "bbox_of",
    "center_of",
    "context_lon_range",
    "curve_shape",
    "distance_km",
    "geojson",
    "haversine_km",
    "intersect",
    "point_shape",
    "shape_for",
    "window_overlap",
    "_parse_date",
]
