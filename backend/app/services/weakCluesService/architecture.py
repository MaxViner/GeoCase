"""Архитектурный пояс: стиль/материал жилья → широтная полоса.

TZ_ZONE_CHANNELS 3.5:
- таблица «стиль → пояс» (бревно/кирпич/саман, кровля, ставни,
  резьба, плетень vs штакетник);
- зона kind=band (грубее полигона вида, но отсеивает
  «центр / юг / Зауралье»);
- приёмка: кадр усадьбы подтверждает «центр Европейской России».
"""

from __future__ import annotations

import json
from pathlib import Path

_BELTS_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "geo" / "architecture_belts.json"
)

_belts: dict | None = None


def _load() -> dict:
    global _belts

    if _belts is not None:
        return _belts

    try:
        _belts = json.loads(_BELTS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _belts = {"belts": {}, "material_hints": {}}

    return _belts


def architecture_belts() -> dict:
    return _load().get("belts", {})


def material_hints() -> dict:
    return _load().get("material_hints", {})


def belt_for_style(label: str | None) -> dict | None:
    """Первый пояс, чей список стилей содержит метку."""

    text = str(label or "").casefold()

    for key, data in architecture_belts().items():
        styles = [str(s).casefold() for s in data.get("styles", [])]

        if text in styles:
            return {
                "belt": key,
                "label_ru": data.get("label_ru", key),
                "band": data.get("band"),
                "confidence": data.get("confidence", 0.3),
            }

    return None


def architecture_zone(
    labels: list[str],
    confidence: float = 0.35,
) -> dict | None:
    """Собрать band-зону пояса из набора меток кадра.

    Если несколько поясов подтверждены метками, берётся их
    объединение полос (самая широкая совместимая зона). Одна метка
    → один пояс.
    """

    matched: list[dict] = []

    for label in labels:
        hint = material_hints().get(label)
        belt = belt_for_style(label)

        if belt:
            matched.append(belt)

        if hint:
            for belt_key in hint.get("belts", []):
                data = architecture_belts().get(belt_key)

                if data:
                    matched.append({
                        "belt": belt_key,
                        "label_ru": data.get("label_ru", belt_key),
                        "band": data.get("band"),
                        "confidence": data.get("confidence", 0.3),
                    })

    if not matched:
        return None

    # Если есть несколько поясов — расширяем полосу до их union,
    # но понижаем уверенность (нечёткий сигнал).
    bands = [m["band"] for m in matched if m.get("band")]

    if not bands:
        return None

    lat_min = min(b[0] for b in bands)
    lat_max = max(b[1] for b in bands)
    avg_conf = sum(m["confidence"] for m in matched) / len(matched)
    label_ru = ", ".join(sorted({m["label_ru"] for m in matched}))

    return {
        "kind": "band",
        "geometry": {
            "lat_min": lat_min,
            "lat_max": lat_max,
        },
        "time_window": None,
        "confidence": round(min(avg_conf, confidence), 3),
        "source_table": f"arch_belts:{label_ru}",
        "implies": {
            "region": [lat_min, lat_max],
            "notes": f"архитектурный пояс: {label_ru}",
        },
        "label": f"Архитектура: {label_ru}",
        "hard": False,
    }


__all__ = [
    "architecture_belts",
    "material_hints",
    "belt_for_style",
    "architecture_zone",
]
