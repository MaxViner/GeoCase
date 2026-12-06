"""6.8 Фенологическая точность по кадру: марки сезона → окно дат.

Головые лиственные + зелёная трава + утренник — это не «весна»,
это поздний апрель — начало мая с точностью до недели. Полная
листва — июнь–август; снег — середина ноября — март. Марка
строится по каждой сцене отдельно: пересечение окон всех сцен
даёт дату съёмки, а непересекающиеся окна разных сцен одного
ролико — конфликт «сцена vs сцена» (монтаж из разных сезонов).

ТЗ §6.8 приёмка: окно по кадру 2.23 сужается до раннего мая;
расхождение марок между сценами фиксируется как конфликт
(conFLICT рождает resolver: зоны с непересекающимися time_window
→ zone_conflict).
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from app.core.zone.schema import band_geometry
from app.config import DATA_DIR

_DATA_PATH = (
    DATA_DIR /  "pheno_frames.json"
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


def pheno_frame_table() -> dict | None:
    return _load()


def _rule_matches(rule: dict, metrics: dict, labels: list) -> bool:
    """Правило маркера выполняется на метриках/метках кадра."""

    metrics = metrics or {}
    label_keys = {
        str(l or "").strip().casefold().replace("_", " ") for l in labels or []
    }

    if rule.get("needs_frost_label"):
        # Иней — только по явной метке (маска ice его не отличает).
        table = _load() or {}
        frost_keys = {
            k for k, v in (table.get("labels") or {}).items()
            if v == "early_may_frost"
        }

        if not label_keys & frost_keys:
            return False

    for key, threshold in rule.items():
        if key.endswith("_min"):
            metric = key[: -len("_min")]

            try:
                if float(metrics.get(metric)) < float(threshold):
                    return False
            except (TypeError, ValueError):
                return False

        elif key.endswith("_max"):
            metric = key[: -len("_max")]

            try:
                if float(metrics.get(metric)) > float(threshold):
                    return False
            except (TypeError, ValueError):
                return False

        elif key.endswith("_range"):
            metric = key[: -len("_range")]

            try:
                value = float(metrics.get(metric))
            except (TypeError, ValueError):
                return False

            if not (float(threshold[0]) <= value <= float(threshold[1])):
                return False

    for label_any in rule.get("labels_any") or []:
        key = str(label_any).strip().casefold()

        if key not in label_keys:
            return False

    return True


def frame_marker(labels=None, metrics=None) -> tuple[str, dict] | None:
    """Первый подошедший маркер кадра (ключ, данные)."""

    table = _load()

    if not table:
        return None

    labels_map = table.get("labels", {})
    rules = table.get("metric_rules", {})
    markers = table.get("markers", {})

    # Метка детектора — прямой путь (сама формулировка метки
    # и есть комбинация признаков: «иней + трава + голые деревья»).
    for label in labels or []:
        key = str(label or "").strip().casefold().replace("_", " ")
        marker_key = labels_map.get(key)

        if marker_key and marker_key in markers:
            return marker_key, markers[marker_key]

    # Только метрики (без подписей).
    for marker_key, rule in rules.items():
        if marker_key not in markers:
            continue

        if rule.get("needs_frost_label") or rule.get("labels_any"):
            continue

        if _rule_matches(rule, metrics or {}, labels or []):
            return marker_key, markers[marker_key]

    return None


def pheno_frame_zones(frames, created_at=None) -> list[dict]:
    """Зоны по фено-маркам кадров: band × time_window на каждую сцену.

    frames — список {"metrics": {...}, "labels"/"geo_clues": [...]}
    по сценам/кадрам. Разные окна сцен не пересекаются в resolver —
    рождается zone_conflict «сцена vs сцена».
    """

    table = _load()

    if not table or not frames:
        return []

    ref = None

    if isinstance(created_at, date):
        ref = created_at
    elif created_at:
        try:
            ref = date.fromisoformat(str(created_at)[:10])
        except ValueError:
            ref = None

    year = ref.year if ref else date.today().year
    zones: list[dict] = []
    seen: set[tuple] = set()

    for frame in frames:
        if not isinstance(frame, dict):
            continue

        # Макро-кадры (монеты, стена, снег крупным планом) не задают
        # сезон сцены. Кадр без разметки считаем сценой.
        scene = frame.get("scene")

        if (
            isinstance(scene, dict)
            and scene.get("kind") not in (None, "", "scene")
        ):
            continue

        metrics = frame.get("metrics") or {}
        labels = (
            frame.get("labels")
            or [
                g.get("label")
                for g in (frame.get("geo_clues") or [])
                if isinstance(g, dict)
            ]
        )

        found = frame_marker(labels, metrics)

        if not found:
            continue

        marker_key, data = found
        window = data.get("window") or []

        if len(window) != 2:
            continue

        (m0, d0), (m1, d1) = window

        if m0 <= m1:
            time_window = [
                f"{year:04d}-{m0:02d}-{d0:02d}",
                f"{year:04d}-{m1:02d}-{d1:02d}",
            ]
        else:
            # Сезон через новый год (снег: ноябрь — март).
            anchor = year if (ref and m0 <= ref.month) else year - 1
            time_window = [
                f"{anchor:04d}-{m0:02d}-{d0:02d}",
                f"{anchor + 1:04d}-{m1:02d}-{d1:02d}",
            ]

        geometry = band_geometry(data.get("region"))

        if not geometry:
            continue

        signature = (marker_key, tuple(time_window))

        if signature in seen:
            continue

        seen.add(signature)
        zones.append({
            "kind": "band",
            "geometry": geometry,
            "time_window": time_window,
            "confidence": round(float(data.get("confidence") or 0.5), 2),
            "source_table": f"pheno_frames:{marker_key}",
            "hard": False,
            "label": f"Фено-марка: {data.get('label_ru', marker_key)}",
            "implies": {
                "region": band_geometry(data.get("region")),
                "notes": data.get("notes", ""),
            },
        })

    return zones


__all__ = ["pheno_frame_table", "frame_marker", "pheno_frame_zones"]
