"""4.5 Звук-биоиндикаторы: детекции BirdNET/звука → зона с воротами.

ТЗ §4.5: «цикады/сверчки = юг», «лягушки = тёплое окно», «дятел/
сойка = старый лес». BirdNET-детекция сама по себе — слабый свидетель
(тот же риск, что «водопад» AudioSet). Поэтому зона заводится только
через ворота: без перекрёстной проверки сценой (лес/вода/поле) зона
не создаётся — строка отбраковки вместо тихого ложного сужения.
"""

from __future__ import annotations

import json
from pathlib import Path

_DATA_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "geo" / "sound_zones.json"
)

_table = None

# Ключ вида → классы сцены, которые обязаны подтвердить биотоп.
GATE_SCENE = {
    "cicada": {"forest", "field", "meadow", "broadleaf", "mixed"},
    "cricket": {"field", "meadow", "grass", "steppe"},
    "frog": {"water", "wetland", "marsh", "lake", "river"},
    "woodpecker": {"forest", "mixed", "conifer", "broadleaf", "tree"},
    "owl": {"forest", "mixed", "conifer", "tree"},
    "nightingale": {"forest", "meadow", "bush", "garden", "tree"},
}


def _load() -> dict | None:
    global _table

    if _table is not None:
        return _table

    try:
        _table = json.loads(_DATA_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        _table = None

    return _table


def sound_table() -> dict | None:
    return _load()


def species_for_sound(label: str) -> str | None:
    """Подпись звука → ключ вида в таблице (по русскому/лат. названию)."""

    table = _load()

    if not table:
        return None

    key = str(label or "").strip().casefold()

    for species, data in table.get("species", {}).items():
        if key == species or key == str(data.get("label_ru", "")).casefold():
            return species

    return None


def _scene_matches_gate(species: str, scene_classes) -> bool:
    """Перекрёстная проверка: есть ли в сцене нужный биотоп."""

    gate = GATE_SCENE.get(species)

    if gate is None:
        return True  # нет требования ворот — пропускаем

    classes = {str(c).strip().casefold() for c in (scene_classes or [])}

    return any(
        token in cls for cls in classes for token in gate
    )


def bio_zone(
    species: str,
    *,
    month: int | None = None,
    confidence: float = 0.5,
    scene_classes=None,
) -> dict | None:
    """Собрать band-зону биоиндикатора с воротами.

    Возвращает None (и причину в строке отбраковки на уровне выше),
    если: вид неизвестен, уверенность ниже порога таблицы, месяц вне
    окна вида, или сцена не подтверждает биотоп (ворота).
    """

    table = _load()

    if not table:
        return None

    data = table.get("species", {}).get(species)

    if not data:
        return None

    threshold = float(data.get("threshold_confidence") or 0.5)

    if confidence < threshold:
        return None

    months = data.get("months") or []

    if month is not None and months and month not in months:
        # Активность вида вне сезона — зона не заводится.
        return None

    if not _scene_matches_gate(species, scene_classes):
        # Ворота: без подтверждения сценой зона не создаётся.
        return None

    lat_min = float(data.get("min_lat", 50.0))
    lat_max = float(data.get("max_lat", 68.0))

    return {
        "kind": "band",
        "geometry": {"lat_min": lat_min, "lat_max": lat_max},
        "time_window": None,
        "confidence": round(min(0.85, confidence), 2),
        "source_table": f"sound_zones:{species}",
        "hard": False,
        "label": f"Звук: {data.get('label_ru', species)}",
        "implies": {
            "region": [lat_min, lat_max],
            "notes": data.get("notes", ""),
        },
    }


def bio_zones_from_sounds(
    sounds,
    *,
    month: int | None = None,
    scene_classes=None,
) -> tuple[list[dict], list[dict]]:
    """Из списка звуковых событий → (зоны, строки отбраковки).

    ``sounds`` — элементы с полями ``label``/``name``/``species`` и
    ``confidence``/``max_confidence``.
    """

    zones: list[dict] = []
    rejected: list[dict] = []
    seen: set[str] = set()

    for item in sounds or []:
        if not isinstance(item, dict):
            continue

        label = (
            item.get("species")
            or item.get("label")
            or item.get("label_ru")
            or item.get("name")
            or ""
        )
        species = species_for_sound(label)

        if not species or species in seen:
            continue

        confidence = float(
            item.get("confidence")
            or item.get("max_confidence")
            or 0.0
        )
        zone = bio_zone(
            species,
            month=month,
            confidence=confidence,
            scene_classes=scene_classes,
        )

        if zone:
            zones.append(zone)
            seen.add(species)
        else:
            rejected.append({
                "kind": "zone_rejected",
                "sources": [f"sound:{species}"],
                "message": (
                    f"звук «{species}» не прошёл ворота "
                    "(низкая уверенность/вне сезона/биотоп не подтверждён)"
                ),
            })

    return zones, rejected


__all__ = [
    "sound_table",
    "species_for_sound",
    "bio_zone",
    "bio_zones_from_sounds",
    "GATE_SCENE",
]
