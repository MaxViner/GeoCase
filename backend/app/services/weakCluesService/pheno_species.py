"""Фено-таблица по видам: полоса широт × окно дат.

TZ_ZONE_CHANNELS 3.3:
- по виду и фазе → полоса широт, где фаза активна в эту дату;
- ширина полосы ~1° (2-3 недели), уже общей фазы (3-4°);
- curve-зона kind=curve → пересечение с другими зонами сужает область.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

# Путь к JSON-таблице (внутри app/ — попадает в Docker-образ).
_DATA_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "geo" / "phenology_species.json"
)

# Кэш таблицы (грузится один раз при старте).
_table = None


def _load_table() -> dict | None:
    global _table

    if _table is not None:
        return _table

    try:
        _table = json.loads(_DATA_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        _table = None

    return _table


def species_table() -> dict | None:
    """Загрузить и вернуть таблицу фено-видов."""
    return _load_table()


def _parse_date(value) -> date | None:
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


def _month_day(value: str) -> tuple[int, int]:
    parts = value.split("-")
    return int(parts[0]), int(parts[1])


def _days_between(a: str, b: str) -> int:
    """Количество дней между двумя MM-DD."""
    m1, d1 = _month_day(a)
    m2, d2 = _month_day(b)
    ref = date(2026, 1, 1)
    a_ = ref.replace(month=m1, day=d1)
    b_ = ref.replace(month=m2, day=d2)
    return (b_ - a_).days


def _matches(
    phase_data: dict,
    target_days: int,
    tolerance: int,
) -> list[tuple[float, float, list[int]]]:
    """Полосы, чьё окно фазы накрывает дату с допуском (в днях)."""

    matched = []

    for band_key, window in phase_data.items():
        start_d = _days_between("01-01", _md(window[0]))
        end_d = _days_between("01-01", _md(window[1]))

        if end_d >= start_d:
            inside = start_d - tolerance <= target_days <= end_d + tolerance
            offset = max(0, start_d - target_days, target_days - end_d)
        else:
            # Окно через новый год (например 11-25…03-20).
            inside = (
                target_days >= start_d - tolerance
                or target_days <= end_d + tolerance
            )

            if target_days >= start_d or target_days <= end_d:
                offset = 0
            else:
                offset = min(start_d - target_days, target_days - end_d)

        if not inside:
            continue

        parts = band_key.split("-")
        matched.append((
            float(parts[0]),
            float(parts[1]),
            [start_d, end_d, offset],
        ))

    return matched


def _md(value: str) -> str:
    """MM-DD из MM-DD или YYYY-MM-DD."""

    parts = str(value).split("-")

    return f"{parts[-2]}-{parts[-1]}"


def _closest_band(
    date_value,
    species_name: str,
    phase: str,
    tolerance_days: int = 5,
) -> dict | None:
    """Полосы широт, чьё окно фазы накрывает дату.

    Сначала — строгое совпадение (дата внутри окна): обычно это
    одна-две соседние полосы, то есть 1–2°. Только если строго не
    попало, окно расширяется на ``tolerance_days`` — и тогда берётся
    минимальное покрытие полос, а не все подряд.
    """

    table = species_table()

    if not table:
        return None

    species = table.get("species", {}).get(species_name)

    if not species:
        return None

    phase_data = species.get("phases", {}).get(phase)

    if not phase_data:
        return None

    target = _parse_date(date_value)

    if not target:
        return None

    target_days = _days_between("01-01", f"{target.month:02d}-{target.day:02d}")

    matched = _matches(phase_data, target_days, 0)
    offset = 0

    if not matched:
        for tol in range(1, max(1, int(tolerance_days)) + 1):
            matched = _matches(phase_data, target_days, tol)

            if matched:
                offset = tol
                break

    if not matched:
        return None

    # Минимальное покрытие: если полос больше двух, оставляем
    # соседние с наименьшим сдвигом от даты — иначе зона не сужает.
    matched.sort(key=lambda item: (item[2][2], item[0]))

    lat_min = min(item[0] for item in matched)
    lat_max = max(item[1] for item in matched)

    starts = [item[2][0] for item in matched]
    ends = [item[2][1] for item in matched]
    year = target.year

    def _mdy(days: int) -> date:
        days = max(1, days)
        return date(year, 1, 1) + timedelta(days=days - 1)

    start_date = _mdy(min(starts))
    end_date = _mdy(max(ends))

    if end_date < start_date:
        end_date = end_date.replace(year=end_date.year + 1)

    return {
        "lat_min": lat_min,
        "lat_max": lat_max,
        "window": [start_date.isoformat(), end_date.isoformat()],
        "offset_days": offset,
    }


def species_window(
    species_name: str,
    phase: str,
    date_value,
    tolerance_days: int = 5,
) -> dict | None:
    """Обратная задача: дата + вид + фаза → полоса широт.

    Ширина полосы — 1–2° (окно фазы 1–3 недели), что заметно уже
    общей фазы (3–4°). Если дата вне всех окон с допуском — None.
    """

    return _closest_band(date_value, species_name, phase, tolerance_days)


def species_curve_zone(
    species_name: str,
    phase: str,
    date_value,
    confidence: float = 0.5,
) -> dict | None:
    """Собрать zone kind=curve из видовой фазы и даты."""

    band = species_window(species_name, phase, date_value)

    if not band:
        return None

    table = species_table()
    species = table.get("species", {}).get(species_name, {})

    return {
        "kind": "curve",
        "geometry": {
            "family": "phenology",
            "band": {
                "lat_min": band["lat_min"],
                "lat_max": band["lat_max"],
            },
            "year_window": band["window"],
        },
        "time_window": band["window"],
        "confidence": confidence,
        "source_table": f"pheno_species:{species_name}",
        "implies": {
            "region": [band["lat_min"], band["lat_max"]],
            "species": species_name,
            "phase": phase,
            "notes": f"{species.get('label_ru', species_name)}: фаза {phase}",
        },
        "label": f"Фенология: {species.get('label_ru', species_name)}",
    }


def bloom_hint_from_metrics(
    metrics: dict,
    date_value,
) -> list[dict]:
    """Подсказка по цветению из цветочных масок.

    Возвращает список (species_name, phase, confidence) для видов,
    цветение которых совпадает с маской и датой.
    """

    hints = []

    # Собираем доли цветочных масок.
    white = float(metrics.get("flower_white") or 0.0)
    yellow = float(metrics.get("flower_yellow") or 0.0)
    pink = float(metrics.get("flower_pink") or 0.0)

    table = species_table()

    if not table:
        return hints

    colors = {
        "white": white,
        "yellow": yellow,
        "pink": pink,
    }

    for color, share in colors.items():
        if share < 0.5:
            continue

        for sp_name, sp_data in table.get("species", {}).items():
            if sp_data.get("flower_color") != color:
                continue

            for phase in sp_data.get("phases", {}):
                band = _closest_band(date_value, sp_name, phase)

                if band is not None:
                    hints.append({
                        "species": sp_name,
                        "label_ru": sp_data.get("label_ru", sp_name),
                        "phase": phase,
                        "confidence": round(
                            min(0.8, 0.3 + share * 0.01 + (0.1 if sp_data.get("strong") else 0)),
                            3,
                        ),
                        "band": band,
                    })

    # Убираем дубликаты по виду — оставляем с лучшей уверенностью.
    seen: dict[str, dict] = {}

    for h in hints:
        key = h["species"]
        if key not in seen or h["confidence"] > seen[key]["confidence"]:
            seen[key] = h

    return list(seen.values())


__all__ = [
    "species_table",
    "species_window",
    "species_curve_zone",
    "bloom_hint_from_metrics",
]
