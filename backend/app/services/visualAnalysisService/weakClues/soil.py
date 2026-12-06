"""6.2 Грунт обочины → почвенная зона.

Рыжий песчаный грунт в каре дороги — полесско-верхневолжская
марка: пески ледникового происхождения тянутся дугой через
Тверскую, Псковскую, Витебскую области. Метрика sand есть и
в палитре кадра, но цвет карьера (warmth + sand) без метки
детектора не различает песок обочины и песок карьера — поэтому
канал заводится только по метке, а метрика sand лишь поднимает
уверенность.

ТЗ §6.2 приёмка: таблица «тип грунта → зоны» заведена
(soil_zones.json); на тестовых кадрах подтверждает песчаные
регионы полосы.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.core.zone.schema import band_geometry
from app.config import DATA_DIR

_DATA_PATH = (
    DATA_DIR /  "soil_zones.json"
)

# Доля песчаной маски, при которой метка грунта получает поддержку.
SAND_SUPPORT_SHARE = 8.0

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


def soil_table() -> dict | None:
    return _load()


def soil_zones(labels, metrics=None) -> list[dict]:
    """Band-зоны по типу грунта обочины.

    metrics — средняя палитра кадра: sand-маска подтверждает
    песчаные типы и поднимает confidence.
    """

    table = _load()

    if not table:
        return []

    soils = table.get("soils", {})
    sand = float((metrics or {}).get("sand") or 0.0)
    result: list[dict] = []
    seen: set[str] = set()

    for label in labels or []:
        key = str(label or "").strip().casefold().replace("_", " ")
        soil_key = table.get("labels", {}).get(key)

        if not soil_key or soil_key in seen:
            continue

        data = soils.get(soil_key)

        if not data:
            continue

        seen.add(soil_key)
        geometry = band_geometry(data.get("region"))

        if not geometry:
            continue

        confidence = float(data.get("confidence") or 0.4)

        if soil_key in ("red_sandy", "loess_sandy_loam") and sand >= SAND_SUPPORT_SHARE:
            confidence = min(0.75, confidence + 0.1)

        result.append({
            "kind": "band",
            "geometry": geometry,
            "time_window": None,
            "confidence": round(confidence, 2),
            "source_table": f"soil_zones:{soil_key}",
            "hard": False,
            "label": f"Грунт: {data.get('label_ru', soil_key)}",
            "implies": {
                "region": band_geometry(data.get("region")),
                "notes": data.get("notes", ""),
                "sand_share": sand or None,
            },
        })

    return result


__all__ = ["soil_table", "soil_zones", "SAND_SUPPORT_SHARE"]
