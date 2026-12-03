"""4.3 Снег/лёд: метрика ice + жёсткий конфликт лёд/снег + лето.

Лёд — замёрзшая вода (светлая, голубовато-белая, малонасыщенная).
Отдельно от снега: снег на земле допустим ранней весной, а лёд на
реке в июле — физически невозможен, это жёсткий конфликт (hard).

ТЗ §1 (ворота зон): канал не заводим при слабой модели; здесь —
наоборот, при сильном противоречии (лёд + середина лета) отдаём
zone_conflict и сохраняем априор, а не сужаем в пустоту.
"""

from __future__ import annotations

from datetime import date

from app.core.zone.geometry import parse_date

# Месяцы, в которых лёд на реке физически невозможен (средняя полоса).
HARD_ICE_MONTHS = frozenset({6, 7, 8})

# Пороги площади маски, ниже которых канал не заводим (шум).
MIN_ICE_SHARE = 6.0
MIN_SNOW_SHARE = 12.0


def ice_share(metrics: dict) -> float:
    return float(metrics.get("ice") or 0.0)


def snow_share(metrics: dict) -> float:
    return float(metrics.get("snow") or 0.0)


def has_ice(metrics: dict) -> bool:
    """Лёд подтверждён: доля ледяной маски выше порога."""

    return ice_share(metrics) >= MIN_ICE_SHARE


def has_snow(metrics: dict) -> bool:
    return snow_share(metrics) >= MIN_SNOW_SHARE


def _month_of(value) -> int | None:
    parsed = parse_date(value)
    return parsed.month if parsed else None


def ice_summer_conflict(metrics: dict, date_value) -> dict | None:
    """Жёсткий конфликт: лёд/снег + дата июнь–август → zone_conflict.

    Возвращает зону kind=band с hard=True и time_window, несовместным
    с летней датой, либо None если противоречия нет.
    """

    month = _month_of(date_value)

    if month is None:
        return None

    ice = has_ice(metrics)
    snow = has_snow(metrics)

    if not (ice or snow) and month not in HARD_ICE_MONTHS:
        return None

    # Лёд/снег есть И дата летняя — жёсткий конфликт.
    if (ice or snow) and month in HARD_ICE_MONTHS:
        reason = "лёд на воде" if ice else "снежный покров"
        return {
            "kind": "band",
            "geometry": {"lat_min": 45.0, "lat_max": 70.0},
            "time_window": [f"{_year(date_value):04d}-06-01",
                            f"{_year(date_value):04d}-08-31"],
            "confidence": 0.9,
            "source_table": "scene:ice_snow",
            "hard": True,
            "label": f"Конфликт: {reason} + летняя дата",
            "implies": {
                "notes": (
                    f"{reason} в месяце {month}: лёд/снег несовместимы "
                    "с июнем–августом, гипотеза отбраковывается"
                ),
            },
        }

    return None


def _year(value) -> int:
    parsed = parse_date(value)
    return parsed.year if parsed else date.today().year


def ice_zone(metrics: dict, date_value=None, latitude=None) -> dict | None:
    """Зона льда: подтверждённый лёд сужает широту к северу/холоду.

    Если дата летняя и лёд есть — возвращаем конфликт (hard). Иначе —
    мягкую полосу: лёд вероятен севернее, в холодный сезон.
    """

    conflict = ice_summer_conflict(metrics, date_value)

    if conflict:
        return conflict

    if not has_ice(metrics):
        return None

    lat = latitude if latitude is not None else None

    # Лёд вне лета: полоса холодных широт (север).
    band = {"lat_min": 55.0, "lat_max": 70.0} if lat is None else {
        "lat_min": max(45.0, float(lat) - 3.0),
        "lat_max": min(72.0, float(lat) + 3.0),
    }

    return {
        "kind": "band",
        "geometry": band,
        "time_window": None,
        "confidence": 0.5,
        "source_table": "scene:ice",
        "hard": False,
        "label": "Лёд на воде",
        "implies": {
            "region": [band["lat_min"], band["lat_max"]],
            "notes": f"лёд ≈{ice_share(metrics):g}% площади кадра",
        },
    }


__all__ = [
    "ice_share",
    "snow_share",
    "has_ice",
    "has_snow",
    "ice_summer_conflict",
    "ice_zone",
    "HARD_ICE_MONTHS",
    "MIN_ICE_SHARE",
    "MIN_SNOW_SHARE",
]
