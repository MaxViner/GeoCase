"""Ареалы видов и индикаторов: полигон/полоса вместо широтной полосы.

TZ_ZONE_CHANNELS 3.2:
- жёсткие индикаторы: виноградник/подсолнух — южное ограничение,
  лён/рожь — северное;
- range_geometry(scientific) → polygon или band; fallback на
  текущую полосу species.tree_range / bird_range.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.services.visualAnalysisService.weakClues.species import bird_range, tree_range
from app.config import DATA_DIR

_INDICATORS_PATH = (
    DATA_DIR /  "crop_indicators.json"
)

_indicators: dict | None = None


def _load_indicators() -> dict:
    global _indicators

    if _indicators is not None:
        return _indicators

    try:
        _indicators = json.loads(_INDICATORS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _indicators = {"indicators": {}}

    return _indicators


def indicators() -> dict:
    """Справочник культур-индикаторов."""

    return _load_indicators().get("indicators", {})


def indicator_for_label(label: str | None) -> dict | None:
    """Индикатор по метке детектора (dictionary_label)."""

    text = str(label or "").casefold()

    for data in indicators().values():
        if text == str(data.get("dictionary_label", "")).casefold():
            return data

    return None


def range_geometry(scientific: str | None) -> dict | None:
    """Геометрия ареала вида: polygon (если задан) или band (fallback).

    Возвращает dict для ``zone_from_evidence`` (kind + geometry +
    source_table) либо ``None``.
    """

    name = str(scientific or "").strip()

    if not name:
        return None

    # 1. Культурные индикаторы (виноградник и т. п.) — полигон/полоса.
    for data in indicators().values():
        if str(data.get("scientific", "")).strip().casefold() == name.casefold():
            polygon = data.get("polygon")
            band = data.get("band")

            if isinstance(polygon, dict):
                return {
                    "kind": "polygon",
                    "geometry": polygon,
                    "source_table": f"crop:{data.get('label_ru', name)}",
                    "strong": bool(data.get("strong")),
                }

            if isinstance(band, dict):
                return {
                    "kind": "band",
                    "geometry": band,
                    "source_table": f"crop:{data.get('label_ru', name)}",
                    "strong": bool(data.get("strong")),
                }

    # 2. Дикие деревья — полоса из TREE_SPECIES.
    tree = tree_range(name)

    if tree is not None:
        return {
            "kind": "band",
            "geometry": {"lat_min": tree[0], "lat_max": tree[1]},
            "source_table": f"atlas:{name}",
            "strong": False,
        }

    # 3. Птицы — полоса из BIRD_RANGES.
    bird = bird_range(name)

    if bird is not None:
        return {
            "kind": "band",
            "geometry": {"lat_min": bird[0], "lat_max": bird[1]},
            "source_table": f"atlas:{name}",
            "strong": False,
        }

    return None


def crop_indicator_zone(label: str | None, confidence: float = 0.5) -> dict | None:
    """Зона из метки-индикатора культуры (для location_clues)."""

    data = indicator_for_label(label)

    if not data:
        return None

    geometry = data.get("polygon") or data.get("band")

    if not isinstance(geometry, dict):
        return None

    kind = "polygon" if "coordinates" in geometry else "band"

    return {
        "kind": kind,
        "geometry": geometry,
        "time_window": None,
        "confidence": confidence,
        "source_table": f"crop:{data.get('label_ru', '')}",
        "implies": {
            "region": [
                geometry.get("lat_min", 0) if kind == "band" else None,
                geometry.get("lat_max", 0) if kind == "band" else None,
            ]
            if kind == "band"
            else None,
            "notes": f"{data.get('label_ru')}: {data.get('direction', '')}",
        },
        "label": f"Культура: {data.get('label_ru', '')}",
        "hard": False,
    }


__all__ = [
    "indicators",
    "indicator_for_label",
    "range_geometry",
    "crop_indicator_zone",
]
