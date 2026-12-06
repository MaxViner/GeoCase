"""6.10 Солнечная ориентация сцены: финальный фильтр кандидатов.

Короткие тени, высокое солнце и направление дороги в кадре —
сверхзадача поверх зон: не самостоятельная геометрия, а
азимут-проверка уже отобранных кандидатов. Для каждой точки
берём азимут ближайшей дороги из OSM; если он не согласуется с
азимутом тени (солнце в кадре), кандидат получает штраф.

ТЗ §6.10 приёмка: solar_position + азимут дороги; финальный
фильтр кандидатов. Функция чистая, Overpass мокается.
"""

from __future__ import annotations

import math

from app.config import MAP_SEARCH_OVERPASS_URLS
from app.services.ghostMapService.common.http import HttpError, request_json
from app.services.visualAnalysisService.weakClues.solar import azimuth_consistency

OVERPASS_TIMEOUT = 20

# Радиус поиска дорог вокруг кандидата (метры) и допуск азимута.
ROAD_RADIUS_M = 1500
AZIMUTH_TOLERANCE = 35.0

# Штраф кандидату за несовместимый азимут дороги и тени.
PENALTY = 0.8


def bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Начальный азимут точки→точки, 0..360."""

    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dlon = math.radians(lon2 - lon1)
    y = math.sin(dlon) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlon)

    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def _overpass_road_nodes(lat: float, lon: float, radius_m: int) -> list[tuple]:
    """Узлы дорог вокруг точки (node highway) — для оценки азимута."""

    query = (
        "[out:json][timeout:{timeout}];\n"
        "(\n"
        "  node(around:{radius},{lat},{lon})[highway~\"^(motorway|trunk|primary|secondary|tertiary|unclassified|residential|service|track)$\"];\n"
        ");\n"
        "out 200;\n"
    ).format(lat=lat, lon=lon, radius=radius_m, timeout=OVERPASS_TIMEOUT)

    try:
        payload = request_json(
            MAP_SEARCH_OVERPASS_URLS,
            method="GET",
            params={"data": query},
            timeout=OVERPASS_TIMEOUT,
            attempts=1,
            backoff=1.0,
        )
    except HttpError:
        return []

    points: list[tuple] = []

    for el in payload.get("elements") or []:
        if isinstance(el, dict) and el.get("lat") is not None and el.get("lon") is not None:
            points.append((float(el["lat"]), float(el["lon"])))

    return points


def road_azimuth_at(lat: float, lon: float, radius_m: int = ROAD_RADIUS_M, fetch=None) -> float | None:
    """Ось ближайшей дороги вокруг точки (0..180).

    Берём двух ближайших узлов дороги и считаем азимут между
    ними; <2 точек — None. fetch — инъекция точек (тесты).
    """

    points = fetch(lat, lon, radius_m) if fetch else _overpass_road_nodes(lat, lon, radius_m)

    if len(points) < 2:
        return None

    def d2(p):
        dlat = (p[0] - lat) * 111.32
        dlon = (p[1] - lon) * 111.32 * math.cos(math.radians(lat))
        return dlat * dlat + dlon * dlon

    ordered = sorted(points, key=d2)[:4]
    best_pair = None
    best_span = -1.0

    for i in range(len(ordered)):
        for j in range(i + 1, len(ordered)):
            span = d2(ordered[i]) + d2(ordered[j])

            if span > best_span:
                best_span = span
                best_pair = (ordered[i], ordered[j])

    if best_pair is None:
        return None

    az = bearing(best_pair[0][0], best_pair[0][1], best_pair[1][0], best_pair[1][1])

    return round(az % 180.0, 1)


def apply_solar_filter(
    candidates: list[dict],
    sun: dict,
    fetch=None,
    tolerance: float = AZIMUTH_TOLERANCE,
) -> dict:
    """Финальный фильтр: согласовать азимут дороги кандидата с тенью.

    sun — details улики солнца (shadow_azimuth_deg). Модифицирует
    кандидатов на месте (confidence * PENALTY при несовпадении) и
    возвращает сводку.
    """

    shadow = sun.get("shadow_azimuth_deg") or sun.get("azimuth_deg")

    if shadow is None or not candidates:
        return {"checked": 0, "penalised": 0, "notes": "нет данных о тени"}

    try:
        shadow = float(shadow)
    except (TypeError, ValueError):
        return {"checked": 0, "penalised": 0, "notes": "азимут тени нечисловой"}

    checked = 0
    penalised = 0

    for item in candidates:
        lat = item.get("lat")
        lon = item.get("lon")

        if lat is None or lon is None:
            continue

        az = road_azimuth_at(float(lat), float(lon), fetch=fetch)

        if az is None:
            continue

        checked += 1
        result = azimuth_consistency(az, shadow, tolerance_deg=tolerance)
        item["solar_delta_deg"] = result.get("delta_deg")

        if result.get("consistent") is False:
            item["confidence"] = round(float(item.get("confidence") or 0.3) * PENALTY, 3)
            item["solar_mismatch"] = True
            penalised += 1

    return {
        "checked": checked,
        "penalised": penalised,
        "shadow_azimuth_deg": shadow,
        "tolerance_deg": tolerance,
    }


__all__ = [
    "bearing",
    "road_azimuth_at",
    "apply_solar_filter",
    "_overpass_road_nodes",
]
