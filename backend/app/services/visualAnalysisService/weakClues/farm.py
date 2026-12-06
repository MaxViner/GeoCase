"""6.5 Сельхозархитектура: амбар/элеватор → марка «город/село».

Тёмный амбар у дороги — не столько координата, сколько профиль
местности: сельский. Зона широкая (вся сельская Россия), зато
implies.settlement даёт фильтру кандидатов понятный сигнал:
многоэтажки и «городские» гипотезы при сельской марке тише,
просёлочные дороги и урочища — громче.

ТЗ §6.5 приёмка: тип строений — марка сельской местности и
хозяйственного профиля; грубый фильтр «город/село».
"""

from __future__ import annotations

import json
from pathlib import Path

from app.core.zone.schema import band_geometry
from app.config import DATA_DIR

_DATA_PATH = (
    DATA_DIR /  "farm_zones.json"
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


def farm_table() -> dict | None:
    return _load()


def farm_zones(labels) -> list[dict]:
    """Band-зоны + settlement-марка по сельскохозяйственным постройкам."""

    table = _load()

    if not table:
        return []

    markers = table.get("markers", {})
    result: list[dict] = []
    seen: set[str] = set()

    for label in labels or []:
        key = str(label or "").strip().casefold().replace("_", " ")
        marker_key = table.get("labels", {}).get(key)

        if not marker_key or marker_key in seen:
            continue

        data = markers.get(marker_key)

        if not data:
            continue

        seen.add(marker_key)
        geometry = band_geometry(data.get("region"))

        if not geometry:
            continue

        result.append({
            "kind": "band",
            "geometry": geometry,
            "time_window": None,
            "confidence": round(float(data.get("confidence") or 0.4), 2),
            "source_table": f"farm_zones:{marker_key}",
            "hard": False,
            "label": f"Застройка: {data.get('label_ru', marker_key)}",
            "implies": {
                "region": band_geometry(data.get("region")),
                "settlement": data.get("settlement"),
                "notes": data.get("notes", ""),
            },
        })

    return result


__all__ = ["farm_table", "farm_zones"]
