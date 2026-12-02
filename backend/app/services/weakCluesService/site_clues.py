"""Улики следов поселения и формы дороги из гео-улик детектора.

Grounding DINO находит «остатки фундамента», «зарастающую канаву»,
«насыпь» и «берёзовый лес» как объекты кадра. Но движку нужны не
объекты, а улики с implies: «здесь был бывший населённый пункт»,
«дорога меняла профиль». Этот модуль переводит подписи детектора
в контрактные улики.

Ноль моделей, ноль сети: работает на уже собранном result стадии
visual_analysis.
"""

from __future__ import annotations


# Тип гео-улики (dictionary.py) → kind контрактной улики.
TYPE_TO_CLUE = {
    "building_ruin": "historical_remnant",
    "settlement_trace": "settlement_trace",
    "road_shape": "road_shape",
    "flora": "flora",
    "terrain_trace": "historical_remnant",
}

# Отдельные подписи с повышенной ценностью: они несут конкретный
# признак (примыкание, число дворов), а не просто «что-то старое».
LABEL_HINTS = {
    "road junction or side road": {"junction": True},
    "road embankment or cutting": {"profile": "embankment"},
    "overgrown clearing with rectangular outline": {"site_type": "clearing"},
    "abandoned village site near road": {"site_type": "village_site"},
    "old fruit trees among wild growth": {"site_type": "orchard"},
    "birch and mixed forest": {"species": "birch_mixed"},
}

# Минимальная уверенность, чтобы завести улику. Ниже — шум.
MIN_CONFIDENCE = 0.30


def clues_from_geo(
    unique_geo_clues: list[dict],
    duration: float,
) -> list[dict]:
    """Собрать контрактные улики из сводки гео-улик детектора."""

    result = []
    seen: set[str] = set()

    for item in unique_geo_clues or []:
        if not isinstance(item, dict):
            continue

        label = str(item.get("label") or "").casefold()
        clue_type = str(item.get("type") or "")
        kind = TYPE_TO_CLUE.get(clue_type)

        if not kind or not label:
            continue

        confidence = _number(item.get("max_confidence"))

        if confidence < MIN_CONFIDENCE:
            continue

        weight = round(min(0.85, confidence + 0.1), 3)
        key = f"{kind}:{label}"

        if key in seen:
            continue

        seen.add(key)

        details = dict(LABEL_HINTS.get(label, {}))
        details["origin"] = "geo_clue"
        details["confidence"] = round(confidence, 3)
        details["frame_count"] = int(_number(item.get("frame_count"), 1))

        result.append({
            "kind": kind,
            "label": item.get("label_ru") or label,
            "text": (
                f"{item.get('label_ru') or label}: "
                f"в {details['frame_count']} кадр(ах), "
                f"уверенность {round(confidence * 100)}%"
            ),
            "confidence": weight,
            "country_hints": {},
            "start": 0.0,
            "end": duration,
            "artifact": None,
            "frame_artifact": None,
            "details": details,
        })

    return result


def _number(value, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default

    return result if result == result else default


__all__ = ["clues_from_geo", "TYPE_TO_CLUE", "MIN_CONFIDENCE"]
