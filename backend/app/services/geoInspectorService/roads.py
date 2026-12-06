"""6.3 Класс дороги: обустройство → класс → Overpass-фильтр.

Асфальт с разметкой без отбойника и с песчаной обочиной — это
региональная дорога, не федеральная (у федералов отбойники на
поворотах и твёрдые обочины). Класс, выведенный по обустройству,
превращается в фильтр OSM: в окрестности гипотезы должна
 найтись дорога соответствующего highway-класса. Км-столб Р-132
(идентификационная) при этом согласуется с «federal» — сверка
`matches_km_post`.

ТЗ §6.3 приёмка: класс по обустройству согласован с км-столбом
(если он есть) и фильтрует кандидатов Overpass.
"""

from __future__ import annotations

import re

from app.config import MAP_SEARCH_OVERPASS_URLS
from app.services.ghostMapService.common.http import HttpError, request_json

OVERPASS_TIMEOUT = 30

# Класс дороги → значения тега highway в OSM.
CLASS_HIGHWAY = {
    "federal": ["motorway", "trunk", "primary"],
    "regional": ["secondary", "tertiary"],
    "local": ["unclassified", "residential"],
    "access": ["service", "track", "footway", "path"],
}

# Шумовая улика (infrastructure.classify_road_noise) → наш класс.
NOISE_TO_CLASS = {
    "трасса": "federal",
    "местная дорога": "local",
    "дачная дорога": "access",
}

# Федеральные трассы: М/Р/А + необязательный дефис/пробел + цифры.
_REF_RE = re.compile(r"^[МРАМ][- ]?\d", re.UNICODE)

# Лексика меток детектора → признаки обустройства (EN из словаря и RU
# из свободной подписи). Полного покрытия нет: канал опирается прежде
# всего на акустический класс (noise_class), а метки лишь уточняют.
ROAD_LABEL_TOKENS = {
    "asphalt": ("asphalt", "шоссе", "трасса", "асфальт"),
    "marking": ("marking", "разметк", "lane line"),
    "guardrail": ("guardrail", "отбойн", "огражд", "barrier"),
    "dirt": ("dirt road", "gravel", "грунт", "просел", "дачн"),
    "hard_shoulder": ("hard shoulder", "тротуар", "бордюр"),
    "sand_shoulder": ("sandy", "sand", "песк"),
}


def features_from_signals(labels=None, noise_class=None, metrics=None):
    """Метки детектора + акустический класс + метрики → features для infer.

    labels — строки geo-улик (EN label или RU подпись), noise_class —
    «трасса/местная дорога/дачная дорога» из road_noise, metrics —
    средние по кадрам (sand). Ничего не выводит сам: только собирает.
    """

    text = " ".join(str(label or "") for label in (labels or [])).casefold()
    features: dict = {}

    for key, tokens in ROAD_LABEL_TOKENS.items():
        if any(token in text for token in tokens):
            if key == "sand_shoulder":
                features["shoulder"] = "sand"
            elif key == "hard_shoulder":
                features["shoulder"] = "hard"
            else:
                features[key] = True

    # Песчаная обочина подтверждается метрикой sand: перекрывает «hard».
    sand = float((metrics or {}).get("sand") or 0.0)

    if sand >= 0.15:
        features["shoulder"] = "sand"

    if noise_class:
        features["noise_class"] = noise_class

    return features or None


def infer_road_class(features: dict) -> dict | None:
    """Признаки обустройства → класс дороги.

    features: asphalt, marking, guardrail (bool),
    shoulder ("sand"|"hard"|None), dirt (bool),
    noise_class ("трасса"|"местная дорога"|"дачная дорога"|None).
    """

    if not features:
        return None

    scores = {"federal": 0.0, "regional": 0.0, "local": 0.0, "access": 0.0}

    if features.get("asphalt"):
        scores["federal"] += 0.3
        scores["regional"] += 0.4

    if features.get("marking"):
        scores["federal"] += 0.3
        scores["regional"] += 0.2

    if features.get("guardrail"):
        scores["federal"] += 0.5

    shoulder = str(features.get("shoulder") or "").casefold()

    if shoulder == "sand":
        scores["federal"] -= 0.3
        scores["regional"] += 0.2
        scores["local"] += 0.1

    elif shoulder == "hard":
        scores["federal"] += 0.2
        scores["regional"] += 0.1

    if features.get("dirt"):
        scores["local"] += 0.3
        scores["access"] += 0.4
        scores["federal"] -= 0.4

    noise = str(features.get("noise_class") or "").casefold()

    for key, cls in NOISE_TO_CLASS.items():
        if key in noise:
            scores[cls] += 0.45
            break

    best = max(scores, key=scores.get)

    if scores[best] <= 0:
        return None

    confidence = min(0.75, 0.35 + scores[best] * 0.4)

    return {
        "class": best,
        "highway": CLASS_HIGHWAY[best],
        "confidence": round(confidence, 2),
        "scores": {k: round(v, 2) for k, v in scores.items()},
    }


def matches_km_post(inferred: dict, road_ref: str) -> bool | None:
    """Согласуется ли класс с км-столбом (М/Р/А — федеральные)."""

    if not inferred or not road_ref:
        return None

    ref = str(road_ref).strip().upper()

    if not ref:
        return None

    federal_ref = bool(_REF_RE.match(ref))

    return federal_ref == (inferred.get("class") == "federal")


def _overpass_highways(lat: float, lon: float, radius_m: int) -> list[dict]:
    """Дороги в окрестности: [{highway, lat, lon}, ...]."""

    query = (
        "[out:json][timeout:{timeout}];\n"
        "(\n"
        "  way(around:{radius},{lat},{lon})[highway];\n"
        ");\n"
        "out center tags;\n"
    ).format(lat=lat, lon=lon, radius=radius_m, timeout=OVERPASS_TIMEOUT)

    try:
        payload = request_json(
            MAP_SEARCH_OVERPASS_URLS,
            method="GET",
            params={"data": query},
            timeout=OVERPASS_TIMEOUT,
            attempts=2,
            backoff=1.0,
        )
    except HttpError:
        return []

    roads: list[dict] = []

    for el in payload.get("elements") or []:
        if not isinstance(el, dict):
            continue

        tags = el.get("tags") or {}
        highway = tags.get("highway")

        if not highway:
            continue

        lat_item = el.get("lat")
        lon_item = el.get("lon")

        if lat_item is None and el.get("center"):
            lat_item = el["center"].get("lat")
            lon_item = el["center"].get("lon")

        if lat_item is None or lon_item is None:
            continue

        roads.append({
            "highway": highway,
            "lat": float(lat_item),
            "lon": float(lon_item),
        })

    return roads


def road_class_zone(center, inferred: dict, nearby=None) -> dict | None:
    """Point-зона ближайшей дороги нужного класса (фильтр-подтверждение)."""

    if not inferred or center is None:
        return None

    wanted = set(inferred.get("highway") or [])

    if not wanted:
        return None

    try:
        lat, lon = float(center[0]), float(center[1])
    except (TypeError, ValueError, IndexError):
        return None

    matches = [r for r in (nearby or []) if r.get("highway") in wanted]

    if not matches:
        return None

    def dist(road):
        dlat = (road["lat"] - lat) * 111.32
        dlon = (road["lon"] - lon) * 111.32 * max(0.2, abs(cos_lat(lat)))
        return (dlat * dlat + dlon * dlon) ** 0.5

    nearest = min(matches, key=dist)
    confidence = float(inferred.get("confidence") or 0.4)

    return {
        "kind": "point",
        "geometry": {
            "lat": nearest["lat"],
            "lon": nearest["lon"],
            "radius_km": 1.0,
        },
        "time_window": None,
        "confidence": round(min(0.8, confidence + 0.1), 2),
        "source_table": f"overpass:highway:{nearest['highway']}",
        "hard": False,
        "label": (
            f"Дорога класса «{inferred['class']}» в "
            f"{dist(nearest):.1f} км"
        ),
        "implies": {
            "lat": nearest["lat"],
            "lon": nearest["lon"],
            "region": [nearest["lat"] - 0.02, nearest["lat"] + 0.02],
            "class": inferred["class"],
            "notes": f"OSM highway={nearest['highway']}",
        },
    }


def filter_candidates_by_class(
    candidates: list[dict],
    inferred: dict,
    radius_m: int = 2500,
) -> int:
    """Понизить кандидатов, у которых в округе нет дороги нужного класса.

    Возвращает количество пониженных. Сетевой вызов на кандидата;
    мокается в тестах.
    """

    wanted = set(inferred.get("highway") or [])

    if not wanted:
        return 0

    demoted = 0

    for item in candidates:
        lat = item.get("lat")
        lon = item.get("lon")

        if lat is None or lon is None:
            continue

        roads = _overpass_highways(float(lat), float(lon), radius_m)
        hit = any(r.get("highway") in wanted for r in roads)

        if hit:
            item["road_class_confirmed"] = True
        else:
            item["confidence"] = round(float(item.get("confidence") or 0.3) * 0.7, 3)
            item["road_class_miss"] = True
            demoted += 1

    return demoted


def cos_lat(lat: float) -> float:
    from math import cos, radians

    return cos(radians(lat))


__all__ = [
    "CLASS_HIGHWAY",
    "features_from_signals",
    "infer_road_class",
    "matches_km_post",
    "road_class_zone",
    "filter_candidates_by_class",
    "_overpass_highways",
]
