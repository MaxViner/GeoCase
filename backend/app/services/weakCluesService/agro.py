"""5.3 Агропейзаж: круговое орошение / лесополосы / чеки → зона.

Поле — крупный объект: его форма читается даже с обочины (край
круга-дождевалки, линия лесополосы на горизонте). Каждый паттерн
даёт широкую полосу возможного региона; resolver пересекает полосы
нескольких паттернов и сужает область (или даёт zone_conflict,
если паттерны несовместимы).

ТЗ §5.3 приёмка: таблица паттернов заведена; круговое орошение
не даёт севернее ~56°, лесополосы — степной пояс; несовместные
паттерны → строка отбраковки.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.core.zone.schema import band_geometry

_DATA_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "geo" / "agrolandscape.json"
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


def agro_table() -> dict | None:
    return _load()


def pattern_for_label(label: str) -> str | None:
    """Подпись детектора → ключ агропаттерна."""

    table = _load()

    if not table:
        return None

    key = str(label or "").strip().casefold().replace("_", " ")

    return table.get("labels", {}).get(key)


def agro_zones(labels) -> list[dict]:
    """Список band-зон: по одной на каждый опознанный агропаттерн.

    Resolver сам пересекает полосы и генерирует zone_conflict,
    если паттерны несовместимы (пустое пересечение).
    """

    table = _load()

    if not table:
        return []

    patterns = table.get("patterns", {})
    zones: list[dict] = []
    seen: set[str] = set()

    for label in labels or []:
        pattern = pattern_for_label(label)

        if not pattern or pattern in seen:
            continue

        data = patterns.get(pattern)

        if not data:
            continue

        seen.add(pattern)
        geometry = band_geometry(data.get("region"))

        if not geometry:
            continue

        zones.append({
            "kind": "band",
            "geometry": geometry,
            "time_window": None,
            "confidence": round(float(data.get("confidence", 0.4)), 2),
            "source_table": f"agrolandscape:{pattern}",
            "hard": False,
            "label": f"Агропейзаж: {data.get('label_ru', pattern)}",
            "implies": {
                "region": band_geometry(data.get("region")),
                "notes": data.get("notes", ""),
            },
        })

    return zones


__all__ = ["agro_table", "pattern_for_label", "agro_zones"]
