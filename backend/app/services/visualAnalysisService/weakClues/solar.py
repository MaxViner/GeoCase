"""Солнечный канал: обратная задача и азимут-проверка.

TZ_ZONE_CHANNELS 3.1:
- по дате, высоте солнца и азимуту тени → полоса широт (±3°);
- азимут тени vs направление дороги/фасада → штраф кандидату.

Формулы NOAA (без ephem): склонение и уравнение времени
уже реализованы в geoResearchService.research.solar_position,
но обратная задача требует отдельной функции.
"""

from __future__ import annotations

import math
from datetime import date


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def solar_declination(day_of_year: int) -> float:
    """Склонение солнца в радианах по номеру дня года (NOAA)."""

    gamma = 2.0 * math.pi / 365.0 * (day_of_year - 1)

    return (
        0.006918
        - 0.399912 * math.cos(gamma)
        + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2 * gamma)
        + 0.000907 * math.sin(2 * gamma)
        - 0.002697 * math.cos(3 * gamma)
        + 0.00148 * math.sin(3 * gamma)
    )


def latitude_from_sun(
    day_of_year: int,
    altitude_deg: float,
    azimuth_deg: float | None = None,
    utc_offset_hours: float = 3.0,
) -> dict:
    """Обратная задача: дата + высота + азимут → широта.

    Три уравнения сферической астрономии (азимут от севера, NOAA):
        sin(h)  = sin(φ) sin(δ) + cos(φ) cos(δ) cos(H)      (1)
        sin(A) cos(h) = -cos(δ) sin(H)                       (2)
        cos(A) cos(h) = sin(δ) cos(φ) - cos(δ) sin(φ) cos(H) (3)

    Из (2): sin(H) = -sin(A) cos(h) / cos(δ), |H| < 90° → cos(H) > 0.
    Из (1): a·sin(φ) + b·cos(φ) = c, где a = sin(δ),
        b = cos(δ) cos(H), c = sin(h) → φ = ψ ± acos(c/R).
    Уравнение (3) снимает неоднозначность: остаётся только та
    ветвь, у которой невязка мала. Без azimuth решение неединственно.
    """

    altitude = _number(altitude_deg)

    if altitude is None or altitude <= 0:
        return {
            "solutions": [],
            "lat_min": None,
            "lat_max": None,
            "note": "солнце ниже горизонта или нет высоты",
        }

    delta = solar_declination(day_of_year)
    h = math.radians(altitude)
    sin_h = math.sin(h)
    cos_h = math.cos(h)
    sin_delta = math.sin(delta)
    cos_delta = math.cos(delta)

    lat_min = None
    lat_max = None
    solutions = []

    if azimuth_deg is not None:
        az = math.radians(_number(azimuth_deg))
        sin_az = math.sin(az)
        cos_az = math.cos(az)

        # (2): sin(H) = -sin(A)·cos(h) / cos(δ)
        sin_H = -sin_az * cos_h / cos_delta
        sin_H = max(-1.0, min(1.0, sin_H))
        cos_H = math.sqrt(max(0.0, 1.0 - sin_H ** 2))

        # (1): a·sin(φ) + b·cos(φ) = c
        a = sin_delta
        b = cos_delta * cos_H
        c = sin_h
        R_sq = a * a + b * b

        if R_sq <= 0:
            return {
                "solutions": [],
                "lat_min": None,
                "lat_max": None,
                "note": "сингулярная конфигурация",
            }

        R = math.sqrt(R_sq)
        psi = math.atan2(a, b)
        cos_phi_psi = max(-1.0, min(1.0, c / R))
        acos_val = math.acos(cos_phi_psi)

        for sign in (-1.0, 1.0):
            phi = psi + sign * acos_val
            phi_deg = math.degrees(phi)

            if not -90.0 <= phi_deg <= 90.0:
                continue

            # (3) снимает ветвление: проверяем невязку азимута.
            residual = abs(
                cos_az * cos_h
                - (sin_delta * math.cos(phi)
                   - cos_delta * math.sin(phi) * cos_H)
            )

            if residual <= 0.02:
                solutions.append(round(phi_deg, 1))

        if solutions:
            lat_min = round(min(solutions) - 3.0, 1)
            lat_max = round(max(solutions) + 3.0, 1)

    # Если нет azimuth — обратная задача не решается однозначно:
    # высота сама по себе даёт пару «широта × час», а не широту.
    if lat_min is None:
        return {
            "solutions": [],
            "lat_min": None,
            "lat_max": None,
            "note": "нужен азимут: высота одна не задаёт широту",
        }

    return {
        "solutions": sorted(set(solutions)),
        "lat_min": lat_min,
        "lat_max": lat_max,
        "note": (
            f"широта ±3°: {lat_min}–{lat_max}°с.ш. "
            f"решения: {sorted(set(solutions))}"
        ),
    }


def latitude_band(date_value, altitude_deg, azimuth_deg=None, utc_offset=3.0):
    """Широтная полоса из положения солнца — для zone_from_evidence."""

    from datetime import date as _date

    d = _parse_date(date_value)

    if d is None:
        return None

    result = latitude_from_sun(
        d.timetuple().tm_yday,
        altitude_deg,
        azimuth_deg,
        utc_offset,
    )

    if result["lat_min"] is None:
        return None

    return {
        "lat_min": result["lat_min"],
        "lat_max": result["lat_max"],
    }


def azimuth_consistency(
    road_azimuth: float,
    shadow_azimuth: float,
    tolerance_deg: float = 30.0,
) -> dict:
    """Совместимость азимутов.

    Возвращает разницу азимутов (0..180) и флаг совместимости.
    Разница > tolerance → несовместимо (тень не совпадает с дорогой).
    """

    az1 = _number(road_azimuth)
    az2 = _number(shadow_azimuth)

    if az1 is None or az2 is None:
        return {
            "delta_deg": None,
            "consistent": None,
            "note": "нет данных для сравнения",
        }

    # Кратчайший угол между направлениями (0..180)
    delta = abs((az1 - az2) % 360.0)
    if delta > 180.0:
        delta = 360.0 - delta

    return {
        "delta_deg": round(delta, 1),
        "consistent": delta <= tolerance_deg,
        "tolerance_deg": tolerance_deg,
        "note": f"разница {delta:.1f}° {'совместимо' if delta <= tolerance_deg else 'несовместимо'}",
    }


def _parse_date(value) -> date | None:
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def sun_zone(
    date_value,
    altitude_deg,
    azimuth_deg=None,
    utc_offset=3.0,
) -> dict | None:
    """Собрать зону kind=band из положения солнца.

    Возвращает dict, готовый для details.zone в weakClues service.
    """

    band = latitude_band(date_value, altitude_deg, azimuth_deg, utc_offset)

    if not band:
        return None

    return {
        "kind": "band",
        "geometry": band,
        "source_table": "solar:NOAA",
        "label": "Солнечный курс",
        "implies": {
            "region": [band["lat_min"], band["lat_max"]],
            "notes": "широта по высоте/азимуту солнца ±3°",
        },
    }


__all__ = [
    "latitude_from_sun",
    "latitude_band",
    "azimuth_consistency",
    "solar_declination",
    "sun_zone",
]
