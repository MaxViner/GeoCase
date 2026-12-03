"""5.1 Стиль дорожных знаков: ГОСТ/не-ГОСТ → зона страна/регион.

Знак — культурный отпечаток: кириллица на синем фоне (ГОСТ Р 52290)
живёт в России и Беларуси, латиница венской конвенции — в ЕС,
зелёные советские указатели переживают союз на всём постсоветском
пространстве. Канал слабый (знаки возят), поэтому зона — широкая
полоса; несовместные стили не пересекаются → resolver отдаёт
zone_conflict.

ТЗ §5.1 приёмка: таблица стилей заведена; знак ГОСТ сужает до
России/СНГ, латиница — до ЕС; несовместные стили → строка
отбраковки.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.core.zone.schema import band_geometry

_DATA_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "geo" / "sign_styles.json"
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


def sign_table() -> dict | None:
    return _load()


def style_for_label(label: str) -> str | None:
    """Подпись детектора → ключ стиля знака."""

    table = _load()

    if not table:
        return None

    key = str(label or "").strip().casefold().replace("_", " ")

    return table.get("labels", {}).get(key)


def sign_zones(labels) -> list[dict]:
    """Список zone-словарей: по одной на каждый опознанный стиль.

    Resolver сам пересекает полосы и генерирует zone_conflict,
    если несовместные стили (ГОСТ + латиница) не имеют общего
    пересечения.
    """

    table = _load()

    if not table:
        return []

    styles = table.get("styles", {})
    zones: list[dict] = []
    seen: set[str] = set()

    for label in labels or []:
        style = style_for_label(label)

        if not style or style in seen:
            continue

        data = styles.get(style)

        if not data:
            continue

        seen.add(style)
        geometry = band_geometry(data.get("region"))

        if not geometry:
            continue

        zones.append({
            "kind": "band",
            "geometry": geometry,
            "time_window": None,
            "confidence": round(float(data.get("confidence", 0.4)), 2),
            "source_table": f"sign_styles:{style}",
            "hard": False,
            "label": f"Знаки: {data.get('label_ru', style)}",
            "implies": {
                "region": band_geometry(data.get("region")),
                "notes": data.get("notes", ""),
            },
        })

    return zones


__all__ = ["sign_table", "style_for_label", "sign_zones"]
