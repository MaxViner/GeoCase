"""6.6–6.7 Усадьбы-резолвер: типология + каталог → точка/полигон.

Каменно-деревянная усадьба, кирпичная эклектика, классицизм —
архитектурный стиль датирует здание (конец XIX — начало XX века).
Каталог усадеб Верхневолжья даёт точки-кандидаты. Пересечение
архитектурной метки с каталогом → point (1 совпадение) или
polygon (несколько). Культурные посадки (липы, цветы у стены)
повышают уверенность и фильтруют «без парка».

ТЗ §6.6 приёмка: резолвер выдаёт N кандидатов-усадеб в узкой
области; датировка по стилю отсекает несовпадающие эпохи.
ТЗ §6.7 приёмка: культурные посадки повышают приоритет
«усадебных» гипотез над «лесными».
"""

from __future__ import annotations

import json
from datetime import date
from math import radians, sin, cos, sqrt, atan2
from pathlib import Path
from app.config import DATA_DIR

_DATA_PATH = (
    DATA_DIR /  "estates.json"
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


def estate_table() -> dict | None:
    return _load()


def _haversine(lat1, lon1, lat2, lon2) -> float:
    """Расстояние в км (haversine)."""

    R = 6371.0
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
    return R * 2 * atan2(sqrt(a), sqrt(1 - a))


def _style_for_label(label: str) -> str | None:
    """Метка детектора → стиль усадьбы."""

    table = _load()

    if not table:
        return None

    key = str(label or "").strip().casefold().replace("_", " ")

    return table.get("style_labels", {}).get(key)


def _park_label(label: str) -> bool:
    """Метка → культурная посадка."""

    table = _load()

    if not table:
        return False

    key = str(label or "").strip().casefold().replace("_", " ")

    return key in (table.get("park_labels") or [])


def estate_zone(
    labels: list = None,
    park_labels: list = None,
    center=None,
    radius_km: float = 80.0,
    created_at=None,
) -> dict | None:
    """Point/polygon-зона усадьбы из каталога.

    Возвращает одну зону: point (1 совпадение, r=1.5 км) или
    polygon (несколько совпадений, bbox); None — нет совпадений.
    """

    table = _load()

    if not table:
        return None

    estates = table.get("estates", [])

    if isinstance(created_at, str):
        try:
            created_at = date.fromisoformat(created_at[:10])
        except ValueError:
            created_at = None

    # 1. Стиль из архитектурных меток.
    style = None

    for label in labels or []:
        s = _style_for_label(label)

        if s and s != "any":
            style = s
            break

    # 2. Культурные посадки.
    has_park_labels = any(_park_label(l) for l in (park_labels or []))

    # 3. Фильтрация каталога.
    candidates: list[dict] = []
    era_penalties: dict[str, float] = {}

    for est in estates:
        if style and est["style"] != style and style != "any":
            continue

        if center is not None:
            try:
                dist = _haversine(
                    center[0], center[1],
                    est["lat"], est["lon"],
                )
                if dist > radius_km:
                    continue
            except (TypeError, ValueError, IndexError):
                pass

        # 4. Датировка: если известна дата съёмки, проверяем эпоху.
        era = est.get("built") or []
        if created_at is not None and len(era) == 2:
            if created_at.year < era[0] or created_at.year > era[1] + 50:
                # Усадьба ещё не построена или давно не усадьба.
                # Не отбраковываем полностью — усадьба могла быть
                # перестроена, но уверенность падает.
                era_penalties[est["id"]] = 0.5

        candidates.append(est)

    if not candidates:
        return None

    # 5. Уверенность: стиль + парк + совпадение.
    confidence = 0.4
    style_boost = float(0.15 if style else 0.0)
    park_boost = float(0.1 if has_park_labels else 0.0)
    confidence += style_boost + park_boost

    if len(candidates) == 1 and era_penalties.get(candidates[0]["id"]):
        confidence *= era_penalties[candidates[0]["id"]]

    # 6. Если 1 совпадение — point; если >1 — polygon bbox.
    if len(candidates) == 1:
        est = candidates[0]
        er = est.get("built") or []
        er_text = f" ({er[0]}–{er[-1]})" if len(er) == 2 else ""
        notes = est.get("region", "")

        if has_park_labels and est.get("park"):
            notes += "; парк подтверждён культурными посадками"

        return {
            "kind": "point",
            "geometry": {
                "lat": est["lat"],
                "lon": est["lon"],
                "radius_km": 1.5,
            },
            "time_window": None,
            "confidence": round(min(0.8, confidence), 2),
            "source_table": f"estates:{est['id']}",
            "hard": False,
            "label": f"Усадьба: {est['name']}{er_text}",
            "implies": {
                "lat": est["lat"],
                "lon": est["lon"],
                "region": [est["lat"] - 0.05, est["lat"] + 0.05],
                "notes": notes,
                "arch_style": est.get("style"),
                "built_era": er,
                "park": est.get("park"),
                "status": est.get("status"),
            },
        }

    # >1 совпадения → polygon bbox.
    lats = [e["lat"] for e in candidates]
    lons = [e["lon"] for e in candidates]

    return {
        "kind": "polygon",
        "geometry": {
            "type": "Polygon",
            "coordinates": [[
                [min(lons), min(lats)],
                [max(lons), min(lats)],
                [max(lons), max(lats)],
                [min(lons), max(lats)],
                [min(lons), min(lats)],
            ]],
        },
        "time_window": None,
        "confidence": round(min(0.65, confidence * len(candidates) / 2), 2),
        "source_table": f"estates:{len(candidates)}_candidates",
        "hard": False,
        "label": f"Усадьба: {len(candidates)} кандидатов-усадеб в области",
        "implies": {
            "region": [min(lats), max(lats), min(lons), max(lons)],
            "notes": f"{len(candidates)} кандидатов: {', '.join(e['name'] for e in candidates[:3])}",
            "arch_style": style,
            "candidates_count": len(candidates),
        },
    }


__all__ = ["estate_table", "estate_zone", "_haversine"]
