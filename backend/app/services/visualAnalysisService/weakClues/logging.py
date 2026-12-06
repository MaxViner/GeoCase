"""6.1 Следы хозяйственной деятельности: лесозаготовка → зона + сезон.

Штабель брёвен у обочины — двойная улика: лесосырьевая полоса
(тайга и смешанные леса, не лесостепь и не поле) и временная марка
(рубки идут в сезон, а не в глубокую зиму). Зона — band лесного
пояса; сезон задаётся time_window, и winter-съёмка со штабелем
даёт конфликт окон, а не тихое сужение.

ТЗ §6.1 приёмка: детекция штабелей/вырубки поднимает марку
«лесозаготовка рядом» и фильтрует безлесные гипотезы (фильтр
делает resolver: безлесный polygon из landcover с зону не пуст).
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from app.core.zone.schema import band_geometry
from app.config import DATA_DIR

_DATA_PATH = (
    DATA_DIR /  "logging_zones.json"
)

_table = None


def _load() -> dict | None:
    global _table

    if _table is not None:
        return _table

    try:
        _table = json.loads(_DATA_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        _table = None

    return _table


def logging_table() -> dict | None:
    return _load()


def _parse_date(value) -> date | None:
    if isinstance(value, date):
        return value

    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def logging_zones(labels, created_at=None) -> list[dict]:
    """Band-зоны лесозаготовки с сезонным окном работ."""

    table = _load()

    if not table:
        return []

    zones_data = table.get("zones", {})
    ref = _parse_date(created_at)
    result: list[dict] = []
    seen: set[str] = set()

    for label in labels or []:
        key = str(label or "").strip().casefold().replace("_", " ")
        zone_key = table.get("labels", {}).get(key)

        if not zone_key or zone_key in seen:
            continue

        data = zones_data.get(zone_key)

        if not data:
            continue

        seen.add(zone_key)
        geometry = band_geometry(data.get("region"))

        if not geometry:
            continue

        months = data.get("months") or []
        year = ref.year if ref else date.today().year
        time_window = None

        if len(months) == 2:
            time_window = [
                f"{year:04d}-{months[0]:02d}-01",
                f"{year:04d}-{months[1]:02d}-28",
            ]

            if ref is not None and not (months[0] <= ref.month <= months[1]):
                # Штабель в мороз — бывает (заготовка в запас),
                # но улика заметно тише.
                time_window = None

        confidence = float(data.get("confidence") or 0.4)

        if ref is not None and len(months) == 2 and not (
            months[0] <= ref.month <= months[1]
        ):
            confidence *= 0.6

        result.append({
            "kind": "band",
            "geometry": geometry,
            "time_window": time_window,
            "confidence": round(confidence, 2),
            "source_table": f"logging_zones:{zone_key}",
            "hard": False,
            "label": f"Лесозаготовка: {data.get('label_ru', zone_key)}",
            "implies": {
                "region": band_geometry(data.get("region")),
                "notes": data.get("notes", ""),
                "seasonal": bool(time_window),
            },
        })

    return result


__all__ = ["logging_table", "logging_zones"]
