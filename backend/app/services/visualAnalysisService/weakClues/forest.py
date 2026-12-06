"""6.9 Тип леса: состав древостоя → зональный фильтр.

Ель+берёза, сосновый бор на песках, дубрава — три разных пояса.
Метки детектора дают состав напрямую; метрики кадра
(conifer/birch_bark/broadleaf/sand) подтверждают его без подписи:
хвойная маскулятура + берёзовая кора + широкий лист = смешанный
лес. Каждый тип — band; пересечение с прочими зонами делает
resolver.

ТЗ §6.9 приёмка: состав древостоя → карты лесов/зональный
фильтр; метрики уже есть в metrics.py, карты лесов — OSM landuse
(4.1 landcover_polygon_zone).
"""

from __future__ import annotations

import json
from pathlib import Path

from app.core.zone.schema import band_geometry
from app.config import DATA_DIR

_DATA_PATH = (
    DATA_DIR /  "forest_types.json"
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


def forest_table() -> dict | None:
    return _load()


def _metric_match(rule: dict, metrics: dict) -> bool:
    """Выполняются ли пороги метрик правила на палитре кадра."""

    if not metrics:
        return False

    def value(key):
        try:
            return float(metrics.get(key))
        except (TypeError, ValueError):
            return None

    for suffix, op in (("_min", "ge"), ("_max", "le")):
        for key, threshold in rule.items():
            if not key.endswith(suffix):
                continue

            metric = key[: -len(suffix)]
            got = value(metric)

            if got is None:
                return False

            if op == "ge" and got < float(threshold):
                return False

            if op == "le" and got > float(threshold):
                return False

    for key, span in rule.items():
        if not key.endswith("_range"):
            continue

        metric = key[: -len("_range")]
        got = value(metric)

        if got is None or not (float(span[0]) <= got <= float(span[1])):
            return False

    return True


def forest_type_zones(labels=None, metrics=None) -> list[dict]:
    """Band-зоны по типу леса: метки детектора + подтверждение метриками."""

    table = _load()

    if not table:
        return []

    types = table.get("types", {})
    matched: dict[str, float] = {}

    for label in labels or []:
        key = str(label or "").strip().casefold().replace("_", " ")
        type_key = table.get("labels", {}).get(key)

        if type_key and type_key in types:
            matched[type_key] = max(matched.get(type_key, 0.0), 1.0)

    for type_key, rule in (table.get("metric_rules") or {}).items():
        if type_key not in types:
            continue

        if _metric_match(rule, metrics or {}):
            # Метрики слабее прямой метки: вес 0.7.
            matched[type_key] = max(matched.get(type_key, 0.0), 0.7)

    result: list[dict] = []

    for type_key, weight in matched.items():
        data = types[type_key]
        geometry = band_geometry(data.get("region"))

        if not geometry:
            continue

        confidence = round(float(data.get("confidence") or 0.4) * weight, 2)

        result.append({
            "kind": "band",
            "geometry": geometry,
            "time_window": None,
            "confidence": confidence,
            "source_table": f"forest_types:{type_key}",
            "hard": False,
            "label": f"Лес: {data.get('label_ru', type_key)}",
            "implies": {
                "region": band_geometry(data.get("region")),
                "notes": data.get("notes", ""),
            },
        })

    return result


__all__ = ["forest_table", "forest_type_zones"]
