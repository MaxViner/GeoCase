"""Априорные полосы и рамка поиска.

После автозаполнения полей ввода система строит начальную «рамку»
(frame) и список широтных полос. Если сеть доступна — рамка может
сужаться по административной границе (Nominatim), а км-столбы
дают точки на дорогах. Если нет — рамка остаётся DEFAULT_REGION
(из config.py), а полосы строятся из улик.

Модуль возвращает структурированные данные для движка и GeoJSON
для фронтенда. Сеть вызывается извне (геocode.py).
"""

from __future__ import annotations

from app.config import (
    COUNTRY_BBOX,
    DEFAULT_REGION,
    KM_POST_MATCH_RADIUS_KM,
    MAX_LATITUDE_BANDS,
    PLACE_PRECISION_RADIUS_KM as RADIUS_BY_PRECISION,
)
from app.services.mapLocalizationService.geo_utils import (
    area_km2,
    bbox_from_point,
    bbox_of,
    center_of,
    deg_lat_to_km,
    intersect,
    latitude_band,
    max_side_km,
    number,
    polygon_ring,
    union,
)


def build_priors(values: dict) -> dict:
    """Собрать frame и полосы из полей ввода.

    Возвращает:
    - frame (bbox, area_km2, side_km) — начальная область поиска.
    - bands — ранжированные полосы с пересечением.
    """

    values = values if isinstance(values, dict) else {}

    frame = _build_frame(values)
    bands = _build_bands(values, frame)

    return {
        "schema_version": 1,
        "frame": {
            "bbox": frame,
            "area_km2": area_km2(frame),
            "side_km": max_side_km(frame),
            "center": list(center_of(frame)) if frame else None,
        },
        "bands": bands,
    }


def _build_frame(values: dict) -> list[float] | None:
    """Начальная рамка: пользовательский центр > регион > полосы > DEFAULT_REGION."""

    # 1. Ручной центр с радиусом → рамка.
    center = values.get("center")

    if isinstance(center, dict):
        latitude = number(center.get("lat"))
        longitude = number(center.get("lon"))
        radius_km = number(center.get("radius_km"))

        if latitude is not None and longitude is not None:
            return bbox_from_point(latitude, longitude, radius_km or 20.0)

    # 2. Регион (административный) — координаты из geo (Nominatim).
    region = values.get("region_query")

    if isinstance(region, dict):
        latitude = number(region.get("lat"))
        longitude = number(region.get("lon"))

        if latitude is not None and longitude is not None:
            precision = str(region.get("precision") or "")
            radius = RADIUS_BY_PRECISION.get(precision, 6.0)
            return bbox_from_point(latitude, longitude, radius)

    # 3. GPS-точки → рамка вокруг самой достоверной.
    for point in values.get("gps_points") or []:
        latitude = number(point.get("lat"))
        longitude = number(point.get("lon"))
        radius_km = number(point.get("radius_km"))

        if latitude is not None and longitude is not None:
            return bbox_from_point(
                latitude, longitude, radius_km or 0.5
            )

    # 4. Полоса широт (объединение) → рамка по долготе априора.
    band = values.get("latitude_band")

    if isinstance(band, (list, tuple)) and len(band) >= 2:
        lat_min = number(band[0])
        lat_max = number(band[1])

        if lat_min is not None and lat_max is not None:
            west, east = _longitude_span(values)
            return [west, lat_min, east, lat_max]

    # 5. Априор DEFAULT_REGION.
    return list(DEFAULT_REGION)


def _longitude_span(values: dict) -> tuple[float, float]:
    """Долготная рамка для широтной полосы.

    Полоса сама по себе долготу не знает, но разворачивать её на
    [-180, 180] нельзя: площадь такой области сравнима с площадью
    Земли, и метрика «насколько сузили поиск» становится фиктивной.
    Берём рамку определённой страны, иначе — априорного региона.
    """

    code = str(
        (values.get("country") or {}).get("code") or ""
    ).upper()
    box = COUNTRY_BBOX.get(code)

    if box:
        return (
            number(box.get("lon_min"), DEFAULT_REGION[2]),
            number(box.get("lon_max"), DEFAULT_REGION[3]),
        )

    return (DEFAULT_REGION[2], DEFAULT_REGION[3])


def _build_bands(values: dict, frame: list[float] | None) -> list[dict]:
    """Полосы из улик, пересечённые с рамкой."""

    raw_bands = values.get("bands_detail") or []
    merged_band = values.get("latitude_band")
    result = []

    for item in raw_bands:
        band = latitude_band(item.get("band"))

        if not band:
            continue

        weight = number(item.get("weight"), 0.3)
        source = str(item.get("source") or "")
        label = str(item.get("label") or source)

        # Пересечение с рамкой.
        intersection = intersect(frame, band)

        if not intersection:
            continue

        side = max_side_km(intersection)
        area = area_km2(intersection)

        result.append({
            "id": item.get("id", f"band-{len(result)+1}"),
            "label": label[:120],
            "band": band,
            "bbox": intersection,
            "area_km2": area,
            "side_km": side,
            "weight": round(weight, 3),
            "group": str(item.get("group") or ""),
            "source": source,
            "confidence": round(min(0.99, weight * 1.2), 3),
        })

        if len(result) >= MAX_LATITUDE_BANDS:
            break

    # Если пересечение пустое (полосы расходятся), добавляем
    # объединение как fallback-полосы.
    if not result and merged_band:
        band = latitude_band(merged_band)

        if band and frame:
            intersection = intersect(frame, band)

            if not intersection:
                intersection = band

            result.append({
                "id": "fallback-band",
                "label": "Объединение полос",
                "band": band,
                "bbox": intersection,
                "area_km2": area_km2(intersection),
                "side_km": max_side_km(intersection),
                "weight": 0.15,
                "group": "union",
                "source": "latitude_bands_union",
                "confidence": 0.15,
            })

    return result


# Радиусы точности берутся из config: единый источник для стадии,
# кандидатов и геокода.
__all__ = ["build_priors", "RADIUS_BY_PRECISION"]
