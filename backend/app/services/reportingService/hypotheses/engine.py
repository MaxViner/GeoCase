"""Тир 0: движок гипотез.

Чистый Python, ноль моделей, миллисекунды. Комбинация улик превращается
в проверяемую гипотезу, а гипотезы ранжируются по лог-правдоподобию:

    LL(H) = log(prior) + Σ_групп [вклад лучшей улики группы]

Коррелирующие улики не суммируются как независимые: внутри
ортогональной группы учитывается только сильнейшая. Улика без implies
нейтральна. Улика чужого кластера не поддерживает и не топит гипотезу.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date

from app.config import CONFLICT_NEGATIVE_FACTOR, DEFAULT_REGION
from app.services.evidence.clustering import GLOBAL_CLUSTER
from app.services.evidence.contract import (
    TYPE_MAP,
    build_context,
)

LR_POS = 3.0
LR_NEG = 1.5

# Потолок гипотез в выводе: одна на кластер + лучшие по LL.
MAX_HYPOTHESES = 6
SOFTMAX_TOP = 5

# type -> ортогональная группа. Внутри группы считается одна улика.
GROUPS = {
    "phenology": "season",
    "bird": "season",
    "vegetation": "season",
    "tree_species": "flora",
    "historical_remnant": "history",
    "km_post": "infra",
    "km_post_match": "infra",
    "road_profile": "infra",
    "traffic_noise": "infra",
    "bridge": "infra",
    "culvert": "infra",
    "place_name": "toponym",
    "sign_text": "toponym",
    "brand": "toponym",
    "coordinates": "geo",
    "terrain": "geo",
    "water": "geo",
    "sound": "audio",
    "language": "text",
    "contact": "text",
    "transport": "text",
    "units": "text",
    "meta": "meta",
}

# Что имеет смысл запросить дополнительно. Порядок — приоритет проверки.
CANDIDATE_CHECKS = (
    "km_post",
    "sign_text",
    "bird",
    "tree_species",
    "road_profile",
)


def _number(value, default: float = 0.0) -> float:
    try:
        number = float(value)

    except (TypeError, ValueError):
        return default

    return number if math.isfinite(number) else default


def _region(value):
    """Привести регион к [lat_min, lat_max]."""

    if isinstance(value, dict):
        low = value.get("lat_min")
        high = value.get("lat_max")

    elif isinstance(value, (list, tuple)) and len(value) >= 2:
        low, high = value[0], value[1]

    else:
        return None

    try:
        low = float(low)
        high = float(high)

    except (TypeError, ValueError):
        return None

    return [min(low, high), max(low, high)]


def _overlap(left, right):
    if not left or not right:
        return None

    low = max(left[0], right[0])
    high = min(left[1], right[1])

    return (low, high) if low <= high else None


def _date_key(value):
    text = str(value or "").strip()[:10]

    return text or None


def _time_overlap(left, right):
    if not left or not right or len(left) < 2 or len(right) < 2:
        return None

    left_start, left_end = _date_key(left[0]), _date_key(left[1])
    right_start, right_end = _date_key(right[0]), _date_key(right[1])

    if not all((left_start, left_end, right_start, right_end)):
        return None

    low = max(left_start, right_start)
    high = min(left_end, right_end)

    return (low, high) if low <= high else None


def _span_share(hit, implied) -> float | None:
    """Какая доля региона улики попала в регион гипотезы.

    Узкая улика внутри широкой гипотезы даёт ~1, а улика, которая
    покрывает гипотезу целиком (априор региона), — маленькую долю.
    """

    if not hit or not implied or len(implied) < 2:
        return None

    span = float(implied[1]) - float(implied[0])

    if span <= 0:
        return 1.0

    return max(0.0, min(1.0, (hit[1] - hit[0]) / span))


def _time_share(hit, implied) -> float | None:
    """Доля временного окна улики, попавшая в окно гипотезы."""

    if not hit or not implied or len(implied) < 2:
        return None

    try:
        hit_start = date.fromisoformat(_date_key(hit[0]))
        hit_end = date.fromisoformat(_date_key(hit[1]))
        implied_start = date.fromisoformat(_date_key(implied[0]))
        implied_end = date.fromisoformat(_date_key(implied[1]))

    except (TypeError, ValueError):
        return None

    span = (implied_end - implied_start).days

    if span <= 0:
        return 1.0

    return max(
        0.0,
        min(1.0, (hit_end - hit_start).days / span),
    )


def normalize_evidence(item: dict) -> dict:
    """Достроить контрактные поля для движка, не теряя исходные."""

    kind = str(item.get("type") or item.get("kind") or "other")
    type_name = TYPE_MAP.get(kind, kind)
    implies = item.get("implies")

    if not isinstance(implies, dict):
        implies = {}

    return {
        **item,
        "type": type_name,
        "cluster_id": item.get("cluster_id") or GLOBAL_CLUSTER,
        "observed": str(
            item.get("observed")
            or item.get("text")
            or item.get("label")
            or type_name
        )[:500],
        "implies": implies,
        "weight": round(
            max(0.05, min(1.0, _number(
                item.get("weight") or item.get("confidence"),
                0.3,
            ))),
            3,
        ),
        "orthogonal_group": (
            item.get("orthogonal_group")
            or GROUPS.get(type_name, "misc")
        ),
    }


def _region_for(implies: dict, context: dict):
    return (
        _region(implies.get("region"))
        or _region(context.get("region"))
        or list(DEFAULT_REGION)
    )


def _time_for(implies: dict, context: dict):
    window = implies.get("time")

    if isinstance(window, (list, tuple)) and len(window) >= 2:
        return [str(window[0]), str(window[1])]

    fallback = context.get("time_window")

    return list(fallback) if fallback else None


def _statement(rule_id: str, ev: dict) -> str:
    implies = ev.get("implies") or {}

    if rule_id == "R1":
        road = implies.get("road_ref") or "дорога"
        km = implies.get("km")
        suffix = f", {km:g} км" if isinstance(km, (int, float)) else ""

        return f"Километровый столб задаёт точку на дороге {road}{suffix}"

    if rule_id == "R2":
        text = implies.get("text") or ev.get("observed") or "топоним"

        return f"Топоним «{text}» указывает на населённый пункт или урочище"

    if rule_id == "R3":
        phase = str(implies.get("phase") or "").strip()
        leaf = implies.get("leaf_pct")

        if leaf is not None and (
            not phase or "листв" in phase.casefold()
        ):
            head = f"листва ≈{leaf}%"
        elif leaf is not None:
            head = f"{phase}, листва ≈{leaf}%"
        else:
            head = phase or "сезонная фаза"

        return f"Фенология: {head} — широтная полоса и окно даты"

    if rule_id == "R4":
        species = implies.get("species") or "вид птицы"

        return f"Ареал вида {species} сужает регион и месяц съёмки"

    if rule_id == "R5":
        road_class = implies.get("class") or "местная"

        return f"Класс дороги «{road_class}» фильтрует кандидатов по типу трассы"

    if rule_id == "R6":
        lat = implies.get("lat")
        lon = implies.get("lon")

        if lat is not None and lon is not None:
            return f"GPS-точка {lat:.5f}, {lon:.5f} — прямое место съёмки"

        return "Координаты из метаданных задают прямое место съёмки"

    if rule_id == "R7":
        return f"Ландшафт и сезон: {ev.get('observed')[:160]}"

    if rule_id == "R8":
        return f"Акустический фон: {ev.get('observed')[:160]}"

    if rule_id == "R9":
        return f"Текстовая улика: {ev.get('observed')[:160]}"

    if rule_id == "R10":
        return (
            "Заброшенное строение с деревом в контуре — "
            "признак длительного запустения"
        )

    return f"Улика {ev.get('type')}: {ev.get('observed')[:160]}"


def _next_check(rule_id: str, ev: dict, region, missing: list[str]) -> str:
    implies = ev.get("implies") or {}

    if rule_id == "R1":
        road = implies.get("road_ref") or "дорогу"
        km = implies.get("km")

        if isinstance(km, (int, float)):
            return (
                f"найти {road}, {km:g} км на карте и сверить "
                "с одометрией и кадром"
            )

        return f"найти {road} на карте и привязать километр"

    if rule_id == "R6":
        return "открыть точку на карте и сверить с кадром и соседними уликами"

    if rule_id == "R3":
        return (
            "сверить фенофазу с фенотаблицей региона и датой файла; "
            "искать кадр с цветущим деревом"
        )

    if rule_id == "R4":
        return (
            f"проверить ареал {implies.get('species') or 'вида'} "
            "и окно месяцев по орнитологическим справочникам"
        )

    if rule_id == "R2":
        return (
            "найти топоним на карте и в списках населённых мест; "
            "сверить с придорожной стелой"
        )

    if rule_id == "R10":
        return (
            "сверить с историческими картами и кадастром, "
            "проверить отсутствие живой застройки в кандидатах"
        )

    if region:
        extra = (
            f"; дополнить: {', '.join(missing)}"
            if missing
            else ""
        )

        return (
            f"спутниковая проверка bbox "
            f"{region[0]:.2f}–{region[1]:.2f}° с.ш.{extra}"
        )

    return "сверить улику с соседними кадрами и картой"


def _rule_seed(rule: dict, ev: dict, context: dict) -> dict:
    implies = ev.get("implies") or {}
    region = _region_for(implies, context)
    time_window = _time_for(implies, context)
    statement = _statement(rule["id"], ev)

    return {
        "rule_id": rule["id"],
        "statement": statement,
        "cluster_id": ev.get("cluster_id") or GLOBAL_CLUSTER,
        "region": region,
        "time": time_window,
        "prior_odds": rule["prior_odds"],
        "source_type": ev.get("type"),
        "source_observed": ev.get("observed"),
        "_evidence": ev,
    }


RULES = (
    {
        "id": "R1",
        "types": ("km_post", "km_post_match"),
        "prior_odds": 2.0,
    },
    {"id": "R2", "types": ("sign_text", "place_name"), "prior_odds": 0.6},
    {"id": "R3", "types": ("phenology",), "prior_odds": 0.3},
    {"id": "R4", "types": ("bird",), "prior_odds": 0.25},
    {
        "id": "R5",
        "types": ("road_profile", "traffic_noise"),
        "prior_odds": 0.15,
    },
    {"id": "R6", "types": ("coordinates",), "prior_odds": 50.0},
    {
        "id": "R7",
        "types": ("vegetation", "terrain", "tree_species"),
        "prior_odds": 0.2,
    },
    {"id": "R8", "types": ("sound",), "prior_odds": 0.15},
    {
        "id": "R9",
        "types": ("brand", "contact", "transport", "units", "language"),
        "prior_odds": 0.2,
    },
    {
        "id": "R10",
        "types": ("historical_remnant",),
        "prior_odds": 0.15,
    },
)

GENERIC_RULE = {"id": "R0", "types": (), "prior_odds": 0.12}


def _strongest(items: list[dict]) -> dict | None:
    if not items:
        return None

    return max(items, key=lambda item: _number(item.get("weight"), 0.0))


def _cluster_types(evidence: list[dict]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = defaultdict(set)

    for ev in evidence:
        result[ev["cluster_id"]].add(ev["type"])

    return result


def _seeds(evidence: list[dict], context: dict) -> list[dict]:
    """По одной гипотезе на каждую пару «кластер + правило»."""

    by_cluster: dict[str, list[dict]] = defaultdict(list)

    for ev in evidence:
        by_cluster[ev["cluster_id"]].append(ev)

    seeds = []

    for cluster_id, items in by_cluster.items():
        used_rules = set()

        for rule in RULES:
            matched = [
                item for item in items
                if item["type"] in rule["types"]
            ]
            strongest = _strongest(matched)

            if strongest is None:
                continue

            seeds.append(_rule_seed(rule, strongest, context))
            used_rules.add(rule["id"])

        if not used_rules:
            strongest = _strongest(items)

            if strongest is not None:
                seeds.append(_rule_seed(
                    GENERIC_RULE,
                    strongest,
                    context,
                ))

        # Кластер есть, а гипотезы нет — это запрещённое состояние.
        if not any(seed["cluster_id"] == cluster_id for seed in seeds):
            strongest = _strongest(items)

            if strongest is not None:
                seeds.append(_rule_seed(
                    GENERIC_RULE,
                    strongest,
                    context,
                ))

    return seeds


def _band_weights(context: dict) -> list[float]:
    """Веса трёх полос по плотности дорог из OSM.

    Ожидается context["road_density"] — три неотрицательных числа
    (например, суммарная длина дорог в каждой полосе). Если данных
    нет или они некорректны, полосы равноправны.
    """

    density = context.get("road_density")

    if not isinstance(density, (list, tuple)) or len(density) < 3:
        return [1 / 3, 1 / 3, 1 / 3]

    values = [max(0.0, _number(value)) for value in density[:3]]
    total = sum(values)

    if total <= 0:
        return [1 / 3, 1 / 3, 1 / 3]

    return [value / total for value in values]


def fallback_priors(context: dict) -> list[dict]:
    """Улик нет — это не «неизвестно», а три априорные полосы."""

    band = _region(context.get("region")) or list(DEFAULT_REGION)
    season = context.get("season") or "сезон не указан"
    time_window = context.get("time_window")
    step = (band[1] - band[0]) / 3 or 1.0
    weights = _band_weights(context)

    priors = []

    for index in range(3):
        low = band[0] + index * step
        high = band[0] + (index + 1) * step
        density_note = (
            ""
            if abs(weights[index] - 1 / 3) < 1e-9
            else f"; плотность дорог {weights[index] * 100:.0f}%"
        )
        priors.append({
            "rule_id": "P0",
            "statement": (
                f"Априор: полоса {low:.1f}–{high:.1f}° с.ш., "
                f"{season}{density_note}; проверить приоритетный кластер"
            ),
            "cluster_id": None,
            "region": [round(low, 3), round(high, 3)],
            "time": list(time_window) if time_window else None,
            # Равные полосы дают 0.1, как раньше; при данных OSM
            # более насыщенная дорогами полоса получает больший prior.
            "prior_odds": round(0.1 * weights[index] * 3, 6),
            "source_type": "prior",
            "source_observed": "приор региона и сезона",
            "_evidence": None,
        })

    return priors


def score(hypo: dict, evidence: list[dict]) -> dict:
    """LL(H) по ортогональным группам с блокировкой чужих кластеров."""

    cluster_id = hypo.get("cluster_id")
    ll = math.log(max(0.01, _number(hypo.get("prior_odds"), 0.1)))
    groups: dict[str, list[dict]] = defaultdict(list)

    for ev in evidence:
        ev_cluster = ev.get("cluster_id") or GLOBAL_CLUSTER

        if cluster_id in (None, GLOBAL_CLUSTER):
            # Гипотеза без своего кластера опирается только на глобальные
            # улики: локализованная улика не «переезжает» в приор.
            if ev_cluster not in (None, GLOBAL_CLUSTER):
                continue

        elif ev_cluster not in (GLOBAL_CLUSTER, None, cluster_id):
            continue

        groups[ev.get("orthogonal_group") or GROUPS.get(
            ev.get("type"),
            "misc",
        )].append(ev)

    support = []
    contradict = []
    contributions = []
    conflicts = []

    for group, items in groups.items():
        best_positive = None
        best_negative = None

        for ev in items:
            implies = ev.get("implies") or {}

            if not implies:
                continue

            weight = max(0.05, min(1.0, _number(ev.get("weight"), 0.3)))
            evidence_region = _region(implies.get("region"))
            evidence_time = implies.get("time")
            hit_region = _overlap(
                evidence_region,
                hypo.get("region"),
            )
            hit_time = _time_overlap(
                evidence_time,
                hypo.get("time"),
            )

            if hit_region or hit_time:
                # А1: положительный вклад масштабируется долей
                # перекрытия. Широкая улика (априор региона) больше
                # не даёт полный вес всем гипотезам сразу.
                shares = []

                region_share = _span_share(
                    hit_region,
                    evidence_region,
                )

                if region_share is not None:
                    shares.append(region_share)

                time_share = _time_share(
                    hit_time,
                    evidence_time,
                )

                if time_share is not None:
                    shares.append(time_share)

                share = max(shares) if shares else 1.0
                value = weight * math.log(LR_POS) * share
                kind = "positive"
            else:
                comparable = (
                    (evidence_region and hypo.get("region"))
                    or (evidence_time and hypo.get("time"))
                )

                if not comparable:
                    # Нет сопоставимого региона/времени — улика нейтральна.
                    continue

                # А1: негативный вклад не масштабируется — штраф за
                # противоречие не зависит от ширины улики.
                value = -weight * math.log(LR_NEG)
                kind = "negative"

            if kind == "positive":
                if best_positive is None or value > best_positive[0]:
                    best_positive = (value, ev)
            elif best_negative is None or value > best_negative[0]:
                # Из противоречий берём самое слабое (наименее негативное).
                best_negative = (value, ev)

        if best_positive is not None:
            value, ev = best_positive
            ll += value
            support.append(_describe(ev, positive=True))
            contributions.append({
                "group": group,
                "llr": round(value, 3),
                "type": ev.get("type"),
            })

        if best_negative is not None:
            value, ev = best_negative
            conflict = best_positive is not None

            if conflict:
                # А3: конфликт внутри группы ослабляет негатив, но не
                # обнуляет. Коэффициент калибруется по прогонам.
                value *= CONFLICT_NEGATIVE_FACTOR
                conflicts.append({
                    "group": group,
                    "support": _describe(best_positive[1]),
                    "contradict": _describe(ev, positive=False),
                })

            ll += value
            contradict.append(_describe(ev, positive=False))
            contributions.append({
                "group": group,
                "llr": round(value, 3),
                "type": ev.get("type"),
                "conflict": conflict,
            })

    probability = 1.0 / (1.0 + math.exp(-ll))

    return {
        "ll": round(ll, 3),
        "confidence": round(min(0.99, max(0.01, probability)), 3),
        "support": support,
        "contradict": contradict,
        "contributions": contributions,
        "conflicts": conflicts,
    }


def _describe(ev: dict, *, positive: bool = True) -> str:
    del positive

    return (
        f"{ev.get('type')}: "
        f"{str(ev.get('observed') or '')[:110]}"
    )


def _missing_for(cluster_id, evidence: list[dict]) -> list[str]:
    available = {
        ev.get("type")
        for ev in evidence
        if ev.get("cluster_id") in (GLOBAL_CLUSTER, cluster_id)
    }

    return [
        name for name in CANDIDATE_CHECKS
        if name not in available
    ][:3]


def _select(scored: list[dict], limit: int) -> list[dict]:
    """Топ по LL, но минимум одна гипотеза на каждый кластер.

    Итоговый список ограничен небольшим потолком: одна гипотеза на
    кластер, затем лучшие по LL. Это защищает UI и отчёт от лавины
    почти одинаковых гипотез.
    """

    limit = max(1, min(MAX_HYPOTHESES, int(limit)))
    by_cluster: dict[str, dict] = {}

    for item in scored:
        key = item.get("cluster_id") or "prior"

        if key not in by_cluster or item["ll"] > by_cluster[key]["ll"]:
            by_cluster[key] = item

    selected = list(by_cluster.values())
    seen = {id(item) for item in selected}

    for item in sorted(scored, key=lambda entry: -entry["ll"]):
        if len(selected) >= limit:
            break

        if id(item) not in seen:
            selected.append(item)
            seen.add(id(item))

    selected.sort(key=lambda entry: -entry["ll"])

    return selected[:limit]


def run(evidence: list[dict], context: dict | None = None) -> dict:
    """Сгенерировать и отранжировать гипотезы. Никогда не вернуть пусто."""

    context = context or build_context({}, 0.0)
    items = [
        normalize_evidence(item)
        for item in (evidence or [])
        if isinstance(item, dict)
    ]

    seeds = _seeds(items, context) if items else []
    used_priors = not seeds

    if used_priors:
        seeds = fallback_priors(context)

    scored = []

    for seed in seeds:
        result = score(seed, items)
        cluster_id = seed.get("cluster_id")
        missing = _missing_for(cluster_id, items)
        source = seed.get("_evidence")
        support = list(result["support"])
        contradict = list(result["contradict"])

        # Улика, из которой построена гипотеза, поддерживает её по
        # определению — даже если у неё нет региона/времени для LL
        # (например, км-столб задаёт дорогу, а не широту).
        if source is not None:
            source_text = _describe(source, positive=True)
            contradict = [
                item for item in contradict
                if item != _describe(source, positive=False)
            ]

            if source_text not in support:
                support.insert(0, source_text)

        scored.append({
            "statement": seed["statement"],
            "cluster_id": cluster_id,
            "confidence": result["confidence"],
            "support": support,
            "contradict": contradict,
            "missing": missing,
            "next_check": _next_check(
                seed["rule_id"],
                seed.get("_evidence") or {
                    "implies": {},
                    "observed": seed["statement"],
                },
                seed.get("region"),
                missing,
            ),
            "ll": result["ll"],
            "ll_confidence": result["confidence"],
            "contributions": result["contributions"],
            "conflicts": result["conflicts"],
            "rule_id": seed["rule_id"],
            "region": seed.get("region"),
            "time": seed.get("time"),
        })

    clusters = {
        seed.get("cluster_id") for seed in seeds
        if seed.get("cluster_id")
    }
    limit = max(5, len(clusters))
    selected = _select(scored, limit)

    # А4: мягкая нормировка топ-5 по LL. Значение честно называется
    # «оценкой уверенности движка», а не вероятностью места.
    _apply_softmax(selected)

    for index, hypothesis in enumerate(selected, start=1):
        hypothesis["id"] = f"H{index}"

    rationale = None

    if used_priors:
        rationale = (
            "Локализованных улик нет: гипотезы построены от региона, "
            "сезона и контекста пользователя. Это стартовые зоны "
            "проверки, а не отказ от вывода."
        )

    return {
        "hypotheses": selected,
        "no_data_rationale": rationale,
        "confidence_label": "оценка уверенности движка",
    }


def _apply_softmax(items: list[dict]) -> None:
    """Нормировать confidence топ-5 гипотез softmax'ом по LL.

    Сигмоид по LL насыщается уже на 3–4 средних уликах. Softmax
    оставляет цифры сопоставимыми между гипотезами, а не выдаёт
    «95%» за вероятность места.
    """

    if not items:
        return

    top = items[:SOFTMAX_TOP]
    values = [_number(item.get("ll")) for item in top]
    peak = max(values)
    exponents = [math.exp(value - peak) for value in values]
    total = sum(exponents) or 1.0

    for item, exponent in zip(top, exponents):
        item["confidence"] = round(
            min(0.99, max(0.01, exponent / total)),
            3,
        )
        item["confidence_kind"] = "softmax_top5"

    for item in items[SOFTMAX_TOP:]:
        value = _number(item.get("ll"))
        item["confidence"] = round(
            min(0.99, max(0.01, 1.0 / (1.0 + math.exp(-value)))),
            3,
        )
        item["confidence_kind"] = "sigmoid"


__all__ = [
    "CANDIDATE_CHECKS",
    "GENERIC_RULE",
    "GROUPS",
    "LR_NEG",
    "LR_POS",
    "MAX_HYPOTHESES",
    "RULES",
    "fallback_priors",
    "normalize_evidence",
    "run",
    "score",
]
