"""5.2 Инфраструктура: признак → пояс.

Материал и тип типовых объектов — бетонные опоры СВ, деревянные
подкосы, плетень vs штакетник vs рабица, бутовые оголовки труб —
культурные пояса. Каждый признак слабый, но таблица «признак →
пояс» превращает набор меток детектора в band-зону: resolver
сам пересекает пояса и генерирует zone_conflict, если они
несовместимы.

ТЗ §5.2 приёмка: таблица заведена; визуальные метки уже есть
(dictionary.py: infrastructure), теперь они дают геометрию.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.core.zone.schema import band_geometry

_DATA_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "geo" / "infrastructure_belts.json"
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


def infra_table() -> dict | None:
    return _load()


def belt_for_label(label: str) -> str | None:
    """Подпись детектора → ключ пояса."""

    table = _load()

    if not table:
        return None

    key = str(label or "").strip().casefold().replace("_", " ")

    return table.get("labels", {}).get(key)


def infrastructure_zones(labels) -> list[dict]:
    """Список band-зон: по одной на каждый опознанный пояс.

    Resolver сам пересекает зоны и генерирует zone_conflict, если
    пояса не имеют общего пересечения.
    """

    table = _load()

    if not table:
        return []

    belts = table.get("belts", {})
    zones: list[dict] = []
    seen: set[str] = set()

    for label in labels or []:
        belt = belt_for_label(label)

        if not belt or belt in seen:
            continue

        data = belts.get(belt)

        if not data:
            continue

        seen.add(belt)
        geometry = band_geometry(data.get("region"))

        if not geometry:
            continue

        zones.append({
            "kind": "band",
            "geometry": geometry,
            "time_window": None,
            "confidence": round(float(data.get("confidence", 0.4)), 2),
            "source_table": f"infra_belts:{belt}",
            "hard": False,
            "label": f"Инфраструктура: {data.get('label_ru', belt)}",
            "implies": {
                "region": band_geometry(data.get("region")),
                "notes": data.get("notes", ""),
            },
        })

    return zones


__all__ = ["infra_table", "belt_for_label", "infrastructure_zones"]
