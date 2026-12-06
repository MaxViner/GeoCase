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

from app.config import (
    CONFLICT_NEGATIVE_FACTOR,
    COUNTRY_BBOX,
    COUNTRY_CONTEXT_MIN_SCORE,
    DEFAULT_REGION,
)
from app.core.engine.conclusions.evidence.clustering import GLOBAL_CLUSTER
from app.core.engine.conclusions.evidence.contract import build_context
TYPE_MAP = {
    "phenology": "phenology",
    "bird_species": "bird",
    "tree_species": "tree_species",
    "historical_remnant": "historical_remnant",
    "km_post": "km_post",
    "km_post_match": "km_post_match",
    "road_noise": "traffic_noise",
    "road_geometry": "road_profile",
    "visual_profile": "vegetation",
    "scene_profile": "vegetation",
    "landcover": "vegetation",
    "sound_event": "sound",
    "audio_profile": "traffic_noise",
    "created_at": "meta",
    "temporal_conflict": "meta",
    "place_mention": "place_name",
    "address": "place_name",
    "coordinates": "coordinates",
    "language": "language",
    "phone": "contact",
    "link": "contact",
    "business": "brand",
    "transport": "transport",
    "units": "units",
    "repetition": "sign_text",
    "road_shape": "road_profile",
    "settlement_trace": "historical_remnant",
    "flora": "tree_species",
    "village_site": "village_site",
}
from app.core.engine.composite import ARCHETYPES, derive as derive_composite
from app.core.engine import archetypes as archetypes_layer

LR_POS = 3.0
LR_NEG = 1.5

# Потолок гипотез в выводе: одна на кластер + лучшие по LL.
MAX_HYPOTHESES = 6
SOFTMAX_TOP = 5

# Гипотеза — это версия места, а не канал досье. Эти типы улик
# поддерживают или противоречат локационной гипотезе, но сами по
# себе её не порождают.
CHANNEL_TYPES = frozenset({
    "phenology",
    "bird",
    "vegetation",
    "sound",
    "language",
    "contact",
    "transport",
    "units",
    "road_profile",
    "traffic_noise",
    "tree_species",
    "historical_remnant",
    "meta",
    "text",
})

# Правила, которые действительно задают место. Остальные правила
# остаются описанием улик и участвуют только в score().
# ТЗ 2.1.4: R3/R4/R7 (фенология, птицы, растительность) порождают
# гипотезы с низким prior — но только когда их полоса действительно
# сужает априор (см. CHANNEL_SEED_RULES в _seeds).
LOCATION_RULES = frozenset({
    "R1", "R2", "R3", "R4", "R6", "R7", "R11", "R13",
})

# Канальные правила-посевов: их улики становятся гипотезой только
# при реальном сужении априорной полосы (ТЗ 2.1.4 + 2.3.2).
CHANNEL_SEED_RULES = frozenset({"R3", "R4", "R7"})

BAND_PRIOR_LABEL = "полоса не сужена (априор)"
BAND_NARROWED_LABEL = "полоса сужена по уликам"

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
    "village_site": "site",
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


def _bbox(value):
    """Нормализовать регион в bbox: широта + долгота.

    Обратная совместимость: список из 2 чисел — старая широтная
    полоса; dict или список из 4 чисел ``[lat_min, lat_max,
    lon_min, lon_max]`` — полноценный bbox (ТЗ 2.1.1).
    """

    if isinstance(value, dict):
        lat_min = value.get("lat_min")
        lat_max = value.get("lat_max")
        lon_min = value.get("lon_min")
        lon_max = value.get("lon_max")

    elif isinstance(value, (list, tuple)) and len(value) >= 4:
        lat_min, lat_max = value[0], value[1]
        lon_min, lon_max = value[2], value[3]

    elif isinstance(value, (list, tuple)) and len(value) >= 2:
        lat_min, lat_max = value[0], value[1]
        lon_min = lon_max = None

    else:
        return None

    try:
        lat_min = float(lat_min)
        lat_max = float(lat_max)

        lon_min = None if lon_min is None else float(lon_min)
        lon_max = None if lon_max is None else float(lon_max)

    except (TypeError, ValueError):
        return None

    result = {
        "lat_min": min(lat_min, lat_max),
        "lat_max": max(lat_min, lat_max),
        "lon_min": lon_min,
        "lon_max": lon_max,
    }

    if lon_min is not None and lon_max is not None:
        result["lon_min"] = min(lon_min, lon_max)
        result["lon_max"] = max(lon_min, lon_max)

    return result


def _region(value):
    """Привести регион к [lat_min, lat_max] (совместимый вид)."""

    box = _bbox(value)

    if not box:
        return None

    return [box["lat_min"], box["lat_max"]]


def _overlap(left, right):
    """Пересечение двух регионов-полос или bbox."""

    left = _bbox(left)
    right = _bbox(right)

    if not left or not right:
        return None

    low = max(left["lat_min"], right["lat_min"])
    high = min(left["lat_max"], right["lat_max"])

    if low > high:
        return None

    result = {
        "lat_min": low,
        "lat_max": high,
        "lon_min": None,
        "lon_max": None,
    }

    # Долгота сравнивается только когда она известна у обеих сторон:
    # старая широтная улика не должна «не пересекаться» с bbox.
    if (
        left["lon_min"] is not None
        and right["lon_min"] is not None
    ):
        lon_low = max(left["lon_min"], right["lon_min"])
        lon_high = min(left["lon_max"], right["lon_max"])

        if lon_low > lon_high:
            return None

        result["lon_min"] = lon_low
        result["lon_max"] = lon_high

    return result


def _contains(outer, inner) -> bool:
    """Полностью ли bbox inner лежит внутри outer."""

    outer = _bbox(outer)
    inner = _bbox(inner)

    if not outer or not inner:
        return False

    if not (
        outer["lat_min"] <= inner["lat_min"] + 1e-9
        and inner["lat_max"] <= outer["lat_max"] + 1e-9
    ):
        return False

    if (
        outer["lon_min"] is not None
        and inner["lon_min"] is not None
    ):
        return (
            outer["lon_min"] <= inner["lon_min"] + 1e-9
            and inner["lon_max"] <= outer["lon_max"] + 1e-9
        )

    return True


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


def _date(value):
    text = _date_key(value)

    if not text:
        return None

    try:
        return date.fromisoformat(text)

    except ValueError:
        return None


def _window(values):
    if not isinstance(values, (list, tuple)) or len(values) < 2:
        return None

    start = _date(values[0])
    end = _date(values[1])

    if start is None or end is None:
        return None

    return (min(start, end), max(start, end))


def _window_text(window) -> str:
    return f"{window[0].isoformat()}…{window[1].isoformat()}"


def _season_window(season, year: int):
    """Широкое окно сезона по словесному описанию сцены."""

    text = str(season or "").casefold()

    if not text:
        return None

    months = None

    if "зим" in text or "снег" in text:
        months = (12, 2)
    elif "лет" in text or "вегетац" in text:
        months = (6, 8)
    elif "осен" in text:
        months = (9, 11)
    elif "весн" in text:
        months = (3, 5)

    if not months:
        return None

    first, last = months

    if last < first:
        # Зимнее окно переходит через новый год.
        return (
            date(year, first, 1),
            date(year + 1, last, _last_day(year + 1, last)),
        )

    return (
        date(year, first, 1),
        date(year, last, _last_day(year, last)),
    )


def _last_day(year: int, month: int) -> int:
    if month == 12:
        return 31

    return (date(year, month + 1, 1) - date(year, month, 1)).days


def _scene_windows(evidence: list[dict]) -> list[tuple]:
    windows = []

    for ev in evidence:
        if ev.get("type") not in ("phenology", "vegetation"):
            continue

        window = _window((ev.get("implies") or {}).get("time"))

        if window:
            windows.append((window, ev))

    return windows


def _file_date(evidence: list[dict], context: dict):
    parsed = _date(context.get("created_at"))

    if parsed:
        return parsed

    for ev in evidence:
        if ev.get("type") != "meta":
            continue

        window = _window((ev.get("implies") or {}).get("time"))

        if window:
            return window[0]

    return None


def _resolve_date_window(evidence: list[dict], context: dict) -> dict:
    """Окно съёмки = фенология/сцена ∩ [−∞, дата файла].

    Если дата файла выпадает из сценического окна, сцена сильнее:
    файл, вероятно, пересохранён или смонтирован. Конфликт не
    усредняется, а возвращается отдельным списком.
    """

    scenes = _scene_windows(evidence)
    file_date = _file_date(evidence, context)
    conflicts = []
    window = None

    if scenes:
        ranked = sorted(
            scenes,
            key=lambda item: _number(item[1].get("weight"), 0.0),
            reverse=True,
        )
        window = ranked[0][0]

        # Сцена против сцены: непересекающиеся окна — признак склейки.
        for other, ev in ranked[1:]:
            if not _overlap_dates(window, other):
                conflicts.append({
                    "kind": "scene_vs_scene",
                    "label": "сцена vs сцена",
                    "support": _describe(ranked[0][1]),
                    "contradict": _describe(ev),
                    "message": (
                        "разные сезоны в кадрах — признак склейки "
                        "кадров из разных мест или сезонов"
                    ),
                })
                break

    if window is None:
        window = _window(context.get("time_window"))
        return {
            "window": window,
            "file_date": file_date,
            "conflicts": conflicts,
        }

    if file_date is not None and not (window[0] <= file_date <= window[1]):
        conflicts.append({
            "kind": "meta_vs_scene",
            "label": "мета vs сцена",
            "support": _describe(scenes[0][1]) if scenes else "сцена",
            "contradict": (
                f"meta: дата файла {file_date.isoformat()} выпадает из "
                f"сценического окна {_window_text(window)}"
            ),
            "message": (
                "дата файла конфликтует со сценой — файл, вероятно, "
                "пересохранён или смонтирован; дата съёмки раньше"
            ),
        })

    end = window[1]

    if file_date is not None and file_date < end:
        end = file_date

    return {
        "window": (window[0], end),
        "file_date": file_date,
        "conflicts": conflicts,
    }


def _overlap_dates(left, right):
    if not left or not right:
        return None

    low = max(left[0], right[0])
    high = min(left[1], right[1])

    return (low, high) if low <= high else None


def _span_share(hit, implied) -> float | None:
    """Какая доля региона улики попала в регион гипотезы.

    Узкая улика внутри широкой гипотезы даёт ~1, а улика, которая
    покрывает гипотезу целиком (априор региона), — маленькую долю.
    Для bbox с долготой берётся доля площади, иначе — широтной полосы
    (обратная совместимость со старыми уликами).
    """

    hit = _bbox(hit)
    implied = _bbox(implied)

    if not hit or not implied:
        return None

    span = implied["lat_max"] - implied["lat_min"]
    lat_share = (
        1.0
        if span <= 0
        else max(
            0.0,
            min(1.0, (hit["lat_max"] - hit["lat_min"]) / span),
        )
    )

    if (
        implied["lon_min"] is None
        or hit["lon_min"] is None
    ):
        return lat_share

    lon_span = implied["lon_max"] - implied["lon_min"]
    lon_share = (
        1.0
        if lon_span <= 0
        else max(
            0.0,
            min(1.0, (hit["lon_max"] - hit["lon_min"]) / lon_span),
        )
    )

    return max(0.0, min(1.0, lat_share * lon_share))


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


def _context_bbox(context: dict) -> dict | None:
    """Априорный bbox с учётом страны съёмки (ТЗ 2.2.1).

    Если профиль явно задал регион — он важнее страны. Если регион
    не задан (или это DEFAULT_REGION), а каналы уверенно указывают
    на страну, движок ищет внутри bbox этой страны.
    """

    context = context or {}
    explicit = bool(context.get("region_explicit"))
    base = _bbox(context.get("region"))

    if explicit and base:
        return base

    countries = context.get("countries") or []

    if isinstance(countries, list):
        ranked = sorted(
            (
                item for item in countries
                if isinstance(item, dict)
            ),
            key=lambda item: -_number(item.get("score"), 0.0),
        )

        if ranked:
            top = ranked[0]
            code = str(top.get("code") or top.get("country") or "")
            score = _number(top.get("score"), 0.0)
            country = COUNTRY_BBOX.get(code)

            if country and score > COUNTRY_CONTEXT_MIN_SCORE:
                country_box = _bbox(country)

                # Если априор уже лежит внутри страны, расширять его
                # до размеров страны не нужно: это ухудшило бы воронку.
                if base and _contains(country_box, base):
                    return base

                return country_box

    return base or _bbox(DEFAULT_REGION)


def _region_for(implies: dict, context: dict):
    return (
        _region(implies.get("region"))
        or _region(_context_bbox(context))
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
        details = ev.get("details") or {}
        lat = _number(details.get("latitude"))
        lon = _number(details.get("longitude"))
        if details.get("validation") == "confirmed" and lat and lon:
            return (
                f"Топоним «{text}» — подтверждён справочником: "
                f"{lat:.5f}, {lon:.5f}"
            )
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

        return f"Фенология: {head} — район и окно даты"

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
        return f"Ландшафт: {ev.get('observed')[:160]}"

    if rule_id == "R8":
        return f"Акустический фон: {ev.get('observed')[:160]}"

    if rule_id == "R9":
        return f"Текстовая улика: {ev.get('observed')[:160]}"

    if rule_id == "R10":
        return "оценить возраст запустения по зарастанию контура"

    if rule_id == "R11":
        return (
            "сверить с историческими картами уезда: малодворные деревни "
            "на лесной дороге; найти на спутнике заросшую поляну "
            "прямоугольной формы у современной трассы"
        )

    if rule_id == "R12":
        implies = ev.get("implies") or {}
        houses = implies.get("house_count")

        if houses:
            return (
                f"Исчезнувшая деревня на {houses} дворов у дороги: "
                "следы застройки и придорожные изменения профиля"
            )

        return (
            "Исчезнувшая малодворная деревня у дороги: "
            "следы поселения и придорожные изменения"
        )

    if rule_id == "R13":
        details = ev.get("details") or {}
        church = details.get("church") or {}
        path = details.get("path") or {}
        foundation = details.get("foundation") or {}
        parts = ["двухэтажная каменная усадьба"]

        if church:
            parts.append(
                "церковь в кадре"
                if church.get("visual_confirmed")
                else "церковь — версия по речи"
            )

        if foundation:
            parts.append("фундамент и остатки кладки")

        if path:
            parts.append("рядом тропинка")

        return "Искать: " + ", ".join(parts) + " в регионе поиска"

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
            "сверить фенофазу с фенотаблицей региона; "
            "искать кадр с цветущим деревом или устойчивым снегом"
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

    if rule_id == "R11":
        houses = implies.get("house_count")

        if houses:
            return (
                f"сверить с историческими картами уезда: деревни ~{houses} дворов "
                "на лесной дороге; найти на спутнике заросшую поляну "
                "прямоугольной формы у современной трассы"
            )

        return (
            "сверить с историческими картами уезда: малодворные деревни "
            "на лесной дороге; спутник: заросшая поляна "
            "у асфальта, прямоугольные контуры, плодовые деревья"
        )

    if rule_id == "R13":
        return (
            "искать усадьбу с церковью и парком на исторических картах "
            "и спутнике; проверить фундамент, подъездную тропинку и "
            "отсутствие жилой застройки"
        )

    if rule_id == "P1":
        archetype = ev.get("archetype") or {}
        check = archetype.get("check") or ""

        if check:
            return check

        return (
            "искать по историческим картам уезда и спутнику "
            "локации этого класса"
        )

    if rule_id in ("P0", "R0"):
        if region:
            return (
                f"сверить априорный сектор "
                f"{region[0]:.2f}–{region[1]:.2f}° с.ш. с картой "
                "дорог; сузить по км-столбам, топонимам, исторической "
                "карте или GPS"
            )

        return "сверить априорный сектор с картой и найти первую зацепку"

    if region:
        return (
            f"спутниковая проверка bbox "
            f"{region[0]:.2f}–{region[1]:.2f}° с.ш.: "
            "сверить дорогу, остатки строений и историческую карту"
        )

    return "сверить улику с соседними кадрами и картой"


def _hard_evidence_kind(rule_id: str, ev: dict | None) -> str | None:
    """Класс валидированной улики, которой разрешено закрыть воронку."""

    ev = ev or {}
    details = ev.get("details") or {}
    type_name = ev.get("type")

    if rule_id == "R6" or type_name == "coordinates":
        return "gps"

    if rule_id == "R2" or type_name in ("place_name", "sign_text"):
        if details.get("validation") == "confirmed":
            return "address"

    if type_name == "km_post_match":
        return "km_post_match"

    if type_name in ("km_post", "km_post_match"):
        match = details.get("osm_match") or {}
        if isinstance(match, dict) and match.get("matched"):
            return "km_post_match"

    return None


def _review_multiplier(seed: dict, context: dict) -> tuple[float, dict | None]:
    """ТЗ 2.2.3: подтверждение/опровержение пользователем.

    Подтверждённая гипотеза получает prior_odds ×5, опровергнутая —
    ×0.1. Сопоставляем по формулировке (она детерминирована), затем
    по паре rule_id + cluster_id.
    """

    reviews = context.get("hypothesis_reviews") or []

    if not isinstance(reviews, list):
        return 1.0, None

    statement = str(seed.get("statement") or "")
    rule_id = seed.get("rule_id")
    cluster_id = seed.get("cluster_id")

    for item in reviews:
        if not isinstance(item, dict):
            continue

        if item.get("statement") and str(item["statement"]) == statement:
            pass
        elif (
            item.get("rule_id") == rule_id
            and item.get("cluster_id") in (None, cluster_id)
        ):
            pass
        else:
            continue

        status = item.get("status")

        if status == "confirmed":
            return 5.0, item

        if status == "rejected":
            return 0.1, item

    return 1.0, None


def _rule_seed(rule: dict, ev: dict, context: dict) -> dict:
    implies = ev.get("implies") or {}
    bbox = _bbox(implies.get("region")) or _bbox(_context_bbox(context))
    region = _region(bbox) or _region_for(implies, context)
    time_window = _time_for(implies, context)
    statement = _statement(rule["id"], ev)
    prior_odds = rule["prior_odds"]
    multiplier, review = _review_multiplier(
        {
            "statement": statement,
            "rule_id": rule["id"],
            "cluster_id": ev.get("cluster_id") or GLOBAL_CLUSTER,
        },
        context,
    )
    prior_odds *= multiplier

    # 2.1.3: R2 с confirmed координатами — заполняем geometry.points
    # (координаты в statement уже добавляет _statement).
    extra_points = None
    if rule["id"] == "R2":
        details = ev.get("details") or {}
        lat = _number(details.get("latitude"))
        lon = _number(details.get("longitude"))
        if details.get("validation") == "confirmed" and lat and lon:
            extra_points = [{"lat": lat, "lon": lon, "source": "place_name"}]

    # ТЗ 2.2.3: пользователь указал фактическую точку — она становится
    # кандидатом даже если справочник её не подтвердил.
    if review and review.get("status") == "confirmed":
        lat = _number(review.get("actual_lat"))
        lon = _number(review.get("actual_lon"))

        if lat is not None and lon is not None:
            extra_points = (extra_points or []) + [{
                "lat": lat,
                "lon": lon,
                "source": "review",
            }]

    seed = {
        "rule_id": rule["id"],
        "statement": statement,
        "cluster_id": ev.get("cluster_id") or GLOBAL_CLUSTER,
        "region": region,
        "bbox": bbox,
        "time": time_window,
        "prior_odds": prior_odds,
        "source_type": ev.get("type"),
        "source_observed": ev.get("observed"),
        "review": review,
        "_evidence": ev,
    }
    if extra_points:
        seed["_extra_points"] = extra_points

    return seed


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
    {
        "id": "R11",
        "types": ("village_site",),
        "prior_odds": 0.35,
    },
    {
        "id": "R13",
        "types": ("estate",),
        "prior_odds": 0.8,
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


def _narrows_prior(band, prior) -> bool:
    """Возвращает True, если band сужает (и пересекает) априор prior."""

    band = _bbox(band)
    prior = _bbox(prior)

    if not band or not prior:
        return False

    if not _overlap(band, prior):
        return False

    prior_lat = prior["lat_max"] - prior["lat_min"]
    band_lat = band["lat_max"] - band["lat_min"]

    if band_lat >= prior_lat - 1e-9:
        # Широта не уже; bbox может сужать только по долготе.
        if (
            band["lon_min"] is None
            or prior["lon_min"] is None
        ):
            return False

        if (
            band["lon_max"] - band["lon_min"]
            >= prior["lon_max"] - prior["lon_min"] - 1e-9
        ):
            return False

    return True


def _is_location_evidence(ev: dict) -> bool:
    """Может ли улика задать место, а не только описать канал."""

    type_name = ev.get("type")
    implies = ev.get("implies") or {}

    if type_name in ("km_post", "km_post_match", "coordinates"):
        return True

    if type_name in ("place_name", "sign_text"):
        details = ev.get("details") or {}
        return details.get("validation") not in ("unknown", "rejected")

    if type_name in CHANNEL_TYPES:
        return False

    # Прочие содержательные улики задают место, только если несут
    # регион или временное окно. Улика без геометрии нейтральна.
    return bool(
        _region(implies.get("region"))
        or implies.get("time")
    )


def evaluate(evidence: list[dict], context: dict) -> dict:
    """Запустить движок гипотез на накопленном досье + контексте.

    Гарантирует непустой результат (хотя бы априор).
    Также возвращает funnel-метрики для 1.3.2 (ширина/площадь полосы).

    Возвращает структуру, идентичную run() плюс словарь funnel.
    """
    result = run(evidence, context)

    # --- Funnel metrics (1.3.2) ---
    top = result.get("hypotheses") or []
    raw_narrowed = result.get("band", {}).get("narrowed", False)

    # ТЗ 2.3.6: «Честность о сужении». Fallback-приоры делят контекст
    # на полосы, но narrowed должен быть True только при реальном
    # сужении уликами. Если нет ни одной локационной улики — сужения
    # нет, показываем априорную полосу (ТЗ 2.3.6).
    has_location_evidence = any(
        _is_location_evidence(ev) for ev in evidence
    )
    narrowed = raw_narrowed and has_location_evidence

    # Согласуем band в результате с funnel.narrowed: срез (1.3.1)
    # читает result["band"], и он должен честно отражать состояние.
    if raw_narrowed and not narrowed:
        result["band"] = {"narrowed": False, "label": BAND_PRIOR_LABEL}

    # Считаем ширину и площадь области топ-гипотезы. Для bbox с
    # долготой добавляем площадь (км²) — это честная метрика сужения
    # «от полос к точкам» (ТЗ 1.3.2).
    LAT_PER_DEG_KM = 111.3195  # км на градус широты

    top_bbox = None

    if top:
        top_bbox = _bbox(top[0].get("bbox") or top[0].get("region"))

    lat_span_deg = None
    band_width_km = None
    band_area_km2 = None

    if top_bbox:
        lat_span_deg = top_bbox["lat_max"] - top_bbox["lat_min"]
        band_width_km = lat_span_deg * LAT_PER_DEG_KM

        if (
            top_bbox.get("lon_min") is not None
            and top_bbox.get("lon_max") is not None
        ):
            middle = (top_bbox["lat_min"] + top_bbox["lat_max"]) / 2
            lon_km = (
                (top_bbox["lon_max"] - top_bbox["lon_min"])
                * LAT_PER_DEG_KM
                * max(0.0, math.cos(math.radians(middle)))
            )
            band_area_km2 = band_width_km * lon_km

            # Диаметр области — большая сторона bbox: критерий раннего
            # выхода смотрит именно на него (ТЗ 1.2.2).
            band_width_km = max(band_width_km, lon_km)

    # Приблизительная априорная ширина (из контекста/страны)
    prior_bbox = _context_bbox(context) or _bbox(DEFAULT_REGION)
    prior_region = _region(prior_bbox)
    prior_span_deg = (
        (prior_region[1] - prior_region[0])
        if prior_region and len(prior_region) == 2
        else None
    )
    prior_band_width_km = prior_span_deg * LAT_PER_DEG_KM if prior_span_deg else None
    prior_area_km2 = None

    if prior_bbox and prior_bbox.get("lon_min") is not None:
        middle = (prior_bbox["lat_min"] + prior_bbox["lat_max"]) / 2
        prior_lon_km = (
            (prior_bbox["lon_max"] - prior_bbox["lon_min"])
            * LAT_PER_DEG_KM
            * max(0.0, math.cos(math.radians(middle)))
        )
        prior_area_km2 = (
            (prior_bbox["lat_max"] - prior_bbox["lat_min"])
            * LAT_PER_DEG_KM
            * prior_lon_km
        )

    # Примечание к полосе
    note_parts = []
    if band_width_km is not None:
        note_parts.append(f"полоса {band_width_km:.0f} км")
    if prior_band_width_km is not None:
        note_parts.append(f"априор {prior_band_width_km:.0f} км")
    if narrowed:
        note_parts.append("сужение")
    note = "; ".join(note_parts) if note_parts else ""

    zone = result.get("zone") or {}

    result["funnel"] = {
        "band_width_km": band_width_km,
        "prior_band_width_km": prior_band_width_km,
        "band_area_km2": band_area_km2,
        "prior_area_km2": prior_area_km2,
        "bbox": top_bbox,
        "narrowed": narrowed,
        "note": note,
        # P0 (TZ_ZONE_CHANNELS §2): площадь пересечения зон и строки
        # отбраковки рядом со старой метрикой полосы.
        "zone_area_km2": zone.get("zone_area_km2"),
        "prior_zone_area_km2": zone.get("prior_zone_area_km2"),
        "zone_active": zone.get("zone_active"),
        "zone_rejected": zone.get("zone_rejected"),
        "zone_narrowed": zone.get("zone_narrowed"),
        "zone_rejections": zone.get("zone_rejections") or [],
    }

    return result


def _seeds(evidence: list[dict], context: dict) -> list[dict]:
    """По одной локационной гипотезе на пару «кластер + правило».

    Прямые правила (R1, R2, R6) порождают гипотезы по matched-уликам.
    Канальные правила (R3/R4/R7 — фенология, птицы, растительность,
    ТЗ 2.1.4) порождают гипотезу только если их полоса действительно
    сужает априорную; иначе улика остаётся аргументом внутри гипотезы
    (ТЗ 2.3.2: гипотеза — это версия места, а не канал досье).
    """

    by_cluster: dict[str, list[dict]] = defaultdict(list)

    for ev in evidence:
        by_cluster[ev["cluster_id"]].append(ev)

    prior = _region(_context_bbox(context)) or list(DEFAULT_REGION)

    # Усадьба — более конкретный класс места, чем «исчезнувшая
    # деревня». При её наличии не сеем деревню: иначе топ-гипотезой
    # снова становится малодворное поселение.
    has_estate = any(
        ev.get("type") == "estate" for ev in evidence
    )

    seeds = []

    for cluster_id, items in by_cluster.items():
        used_rules = set()

        for rule in RULES:
            if rule["id"] not in LOCATION_RULES:
                continue

            if rule["id"] == "R11" and has_estate:
                continue

            if rule["id"] in CHANNEL_SEED_RULES:
                matched = [
                    item for item in items
                    if item["type"] in rule["types"]
                    and _narrows_prior(
                        (item.get("implies") or {}).get("region"),
                        prior,
                    )
                ]
            else:
                matched = [
                    item for item in items
                    if item["type"] in rule["types"]
                    and _is_location_evidence(item)
                ]
            strongest = _strongest(matched)

            if strongest is None:
                continue

            seeds.append(_rule_seed(rule, strongest, context))
            used_rules.add(rule["id"])

        if not used_rules:
            generic = [
                item for item in items
                if _is_location_evidence(item)
            ]
            strongest = _strongest(generic)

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
    """Улик нет — это не «неизвестно», а сетка априорных секторов.

    Область делится на 3×3 по широте и долготе: сужать только широту
    нечестно, потому что долгота остаётся неизвестной. Каждый сектор —
    рабочая зона проверки, а не найденная точка.
    """

    prior_bbox = _context_bbox(context)
    box = _bbox(prior_bbox) or _bbox(DEFAULT_REGION)
    time_window = context.get("time_window")
    weights = _band_weights(context)

    if not box:
        return []

    lat_span = box["lat_max"] - box["lat_min"]
    lat_step = lat_span / 3 if lat_span > 0 else 1.0

    has_lon = (
        box.get("lon_min") is not None
        and box.get("lon_max") is not None
    )
    lon_span = (
        (box["lon_max"] - box["lon_min"])
        if has_lon
        else 0.0
    )
    lon_step = lon_span / 3 if lon_span > 0 else 1.0
    lon_steps = 3 if has_lon else 1

    priors = []

    for lat_index in range(3):
        lat_low = box["lat_min"] + lat_index * lat_step
        lat_high = lat_low + lat_step
        density_note = (
            ""
            if abs(weights[lat_index] - 1 / 3) < 1e-9
            else f"; плотность дорог {weights[lat_index] * 100:.0f}%"
        )

        for lon_index in range(lon_steps):
            lon_low = (
                box["lon_min"] + lon_index * lon_step
                if has_lon
                else None
            )
            lon_high = lon_low + lon_step if has_lon else None
            bbox = {
                "lat_min": round(lat_low, 3),
                "lat_max": round(lat_high, 3),
                "lon_min": (
                    round(lon_low, 3)
                    if lon_low is not None
                    else None
                ),
                "lon_max": (
                    round(lon_high, 3)
                    if lon_high is not None
                    else None
                ),
            }

            if has_lon:
                area = (
                    f"{lat_low:.1f}–{lat_high:.1f}° с.ш., "
                    f"{lon_low:.1f}–{lon_high:.1f}° в.д."
                )
            else:
                area = f"{lat_low:.1f}–{lat_high:.1f}° с.ш."

            priors.append({
                "rule_id": "P0",
                "statement": (
                    f"Априорный сектор {area}{density_note}: "
                    "проверить придорожную застройку и остатки строений"
                ),
                "cluster_id": f"prior-{lat_index}-{lon_index}",
                "region": [round(lat_low, 3), round(lat_high, 3)],
                "bbox": bbox,
                "time": list(time_window) if time_window else None,
                "narrowed": False,
                "band_label": BAND_PRIOR_LABEL,
                # Равные сектора дают 0.1; плотность дорог усиливает
                # широтную полосу внутри сетки.
                "prior_odds": round(0.1 * weights[lat_index], 6),
                "source_type": "prior",
                "source_observed": "априорная сетка региона",
                "_evidence": None,
            })

    return priors


def score(
    hypo: dict,
    evidence: list[dict],
    zone_state: dict | None = None,
    context: dict | None = None,
) -> dict:
    """LL(H) по ортогональным группам с блокировкой чужих кластеров.

    ``zone_state`` — необязательный результат ``zone.resolver.resolve``:
    если он передан, к LL добавляется мягкий вклад зон. Прямой вызов
    ``score(hypo, evidence)`` сохраняет прежнее поведение.
    """

    cluster_id = hypo.get("cluster_id")
    ll = math.log(max(0.01, _number(hypo.get("prior_odds"), 0.1)))
    groups: dict[str, list[dict]] = defaultdict(list)

    for ev in evidence:
        # Дата создания файла и производный сезон не подтверждают
        # место: видео может быть нарезкой из разных съёмок.
        if ev.get("type") == "meta":
            continue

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
            evidence_region = _bbox(implies.get("region"))
            evidence_time = implies.get("time")
            hit_region = _overlap(
                evidence_region,
                _bbox(hypo.get("bbox") or hypo.get("region")),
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

    zone_info = None

    if zone_state:
        from app.core.zone.resolver import zone_ll

        zone_value, zone_info = zone_ll(
            _bbox(hypo.get("bbox") or hypo.get("region")),
            zone_state,
            context,
            hypo_time=hypo.get("time"),
        )

        if zone_info is not None:
            ll += zone_value
            contributions.append({
                "group": "zone",
                "llr": round(zone_value, 3),
                "type": "zone",
                "zone": zone_info,
            })

            if zone_value < 0:
                contradict.append(
                    "зона: гипотеза вне пересечения активных зон"
                )

    probability = 1.0 / (1.0 + math.exp(-ll))

    return {
        "ll": round(ll, 3),
        "confidence": round(min(0.99, max(0.01, probability)), 3),
        "support": support,
        "contradict": contradict,
        "contributions": contributions,
        "conflicts": conflicts,
        "zone": zone_info,
    }


def _describe(ev: dict, *, positive: bool = True) -> str:
    del positive

    return (
        f"{ev.get('type')}: "
        f"{str(ev.get('observed') or '')[:110]}"
    )


def _missing_for(cluster_id, evidence: list[dict]) -> list[str]:
    """Список отсутствующих каналов больше не показывается.

    Отрицательный перечень «не хватает: km_post, sign_text» вводит в
    заблуждение: этих объектов может просто не быть в кадре. Вместо
    него отчёт даёт позитивный список того, что помогло бы.
    """

    del cluster_id, evidence

    return []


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

    date_state = _resolve_date_window(items, context)
    capture_window = date_state["window"]
    date_conflicts = list(date_state["conflicts"])
    # 1.4: дата файла — верхняя граница, а не источник сезона. При
    # конфликте со сценой вес мета-канала падает почти до нуля.
    if any(item.get("kind") == "meta_vs_scene" for item in date_conflicts):
        for ev in items:
            if ev.get("type") == "meta":
                ev["weight"] = round(
                    max(0.05, _number(ev.get("weight"), 0.3) * 0.1),
                    3,
                )
                ev["meta_conflict"] = True

    if capture_window:
        context = {
            **context,
            "time_window": [
                capture_window[0].isoformat(),
                capture_window[1].isoformat(),
            ],
            "file_date": (
                date_state["file_date"].isoformat()
                if date_state["file_date"]
                else None
            ),
        }

    # Композитные улики: производные выводы из сочетания признаков.
    # Добавляются до посева гипотез, чтобы архетип «исчезнувшая
    # деревня у дороги» мог породить собственную гипотезу.
    items = items + [
        normalize_evidence(item)
        for item in derive_composite(items)
    ]

    # Усадьба — конкретный класс места. Композит «исчезнувшая деревня»
    # и деревенские архетипы рядом с ней противопоказаны: иначе вторая
    # гипотеза снова утверждает малодворное поселение.
    if any(item.get("type") == "estate" for item in items):
        items = [
            item for item in items
            if item.get("type") != "village_site"
        ]

    # P0 (TZ_ZONE_CHANNELS §2): собрать зоны и пересечь их до оценки
    # гипотез. Пустая область не отдаётся: резолвер оставляет априор и
    # возвращает строку отбраковки.
    from app.core.zone.resolver import (
        build_zones,
        resolve as resolve_zones,
        snapshot as zone_snapshot,
    )

    zone_state = resolve_zones(build_zones(items, context), context)

    seeds = _seeds(items, context) if items else []
    used_priors = not seeds
    used_geometry = False

    if used_priors:
        # Улик для гипотез нет. Сетка секторов честно говорит «не
        # знаем где», но не подсказывает что искать. Первыми идут
        # архетипы — классы локаций; сетка добирает список до нужной
        # длины и гарантирует, что долготное сужение не потерялось.
        prior_bbox = _context_bbox(context)
        seeds = archetypes_layer.build(context, items, bbox=prior_bbox)
        used_geometry = not seeds

        if len(seeds) < MAX_HYPOTHESES:
            for sector in fallback_priors(context):
                if len(seeds) >= MAX_HYPOTHESES:
                    break
                seeds.append(sector)

    # 4.4 Геометрия места: река + ширина + параллельная тропинка.
    # Улика уже собрана визуальным каналом; движок переносит её в
    # каждую гипотезу, чтобы вывод не терял форму места.
    hydro_text = None

    for item in items:
        details = item.get("details") or {}

        if item.get("kind") == "water" and details.get("origin") == "hydro":
            hydro_text = details.get("geometry_text")
            break

    scored = []

    for seed in seeds:
        seed_zones = (
            None
            if seed.get("rule_id") in ("P0", "P1")
            else zone_state
        )
        result = score(seed, items, seed_zones, context)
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

        region = seed.get("region")
        bbox = seed.get("bbox")

        if seed.get("rule_id") in ("P0", "P1"):
            # Априорный сектор и архетип класса локации не являются
            # сужением по уликам.
            band = {"narrowed": False, "label": BAND_PRIOR_LABEL}
        else:
            band = _band_info(region, context, bbox)
        geometry = _geometry(
            region,
            seed.get("time"),
            source,
            extra_points=seed.get("_extra_points"),
            bbox=bbox,
            zones=zone_state.get("active") or [],
            intersection=zone_state.get("geometry"),
        )
        conflicts = list(result["conflicts"])
        evidence_details = (source or {}).get("details") or {}
        evidence_implies = (source or {}).get("implies") or {}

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
                    "archetype": seed.get("archetype") or {},
                },
                region,
                missing,
            ),
            "ll": result["ll"],
            "ll_confidence": result["confidence"],
            "contributions": result["contributions"],
            "conflicts": conflicts,
            "rule_id": seed["rule_id"],
            "archetype": seed.get("archetype") or {},
            "region": region,
            "bbox": bbox,
            "time": seed.get("time"),
            "geometry": geometry,
            "geometry_text": hydro_text,
            "zone": result.get("zone"),
            "narrowed": band["narrowed"],
            "band_label": band["label"],
            "top1_eligible": _top1_eligible(seed),
            "manual": bool(evidence_details.get("manual")),
            "review": seed.get("review"),
            "source_type": seed.get("source_type"),
            "source_observed": seed.get("source_observed"),
            "implies": evidence_implies,
            "details": evidence_details,
            "hard_evidence": _hard_evidence_kind(
                seed["rule_id"],
                seed.get("_evidence"),
            ),
            "orthogonal_groups": sorted({
                item.get("group")
                for item in result["contributions"]
                if item.get("group")
            }),
        })

    conflict_kinds = [
        item for item in date_conflicts
        if item.get("kind") in ("meta_vs_scene", "scene_vs_scene")
    ]

    for hypothesis in scored:
        for conflict in conflict_kinds:
            if conflict not in hypothesis["conflicts"]:
                hypothesis["conflicts"].append(conflict)

    clusters = {
        seed.get("cluster_id") for seed in seeds
        if seed.get("cluster_id")
    }
    limit = max(5, len(clusters))
    selected = _select(scored, limit)
    selected = _promote_eligible(selected)
    _dedupe_checks(selected)

    # А4: мягкая нормировка топ-5 по LL. Значение честно называется
    # «оценкой уверенности движка», а не вероятностью места.
    _apply_softmax(selected)

    for index, hypothesis in enumerate(selected, start=1):
        hypothesis["id"] = f"H{index}"

    rationale = None

    if used_priors:
        if used_geometry:
            rationale = (
                "Локализованных улик нет: гипотезы построены от региона "
                "и контекста пользователя. Это априорные сектора проверки, "
                "а не найденная точка."
            )
        else:
            rationale = (
                "Локализованных улик нет, но сформированы классы мест "
                "для проверки: это архетипы кандидатов, а не найденные "
                "точки. Каждый класс проверяется по историческим картам "
                "уезда и спутнику."
            )

    narrowed = any(item.get("narrowed") for item in selected)
    band_label = (
        BAND_NARROWED_LABEL if narrowed else BAND_PRIOR_LABEL
    )
    narrowing_note = None

    if not narrowed:
        narrowing_note = (
            "данных для сужения недостаточно; помогут крупный план "
            "знака или километрового столба, панорама перекрёстка, "
            "GPS-точка либо историческая карта с числом дворов"
        )

    return {
        "hypotheses": selected,
        "no_data_rationale": rationale,
        "confidence_label": "оценка уверенности движка",
        "zone": zone_snapshot(zone_state),
        "date_window": (
            [capture_window[0].isoformat(), capture_window[1].isoformat()]
            if capture_window
            else None
        ),
        "band": {
            "narrowed": narrowed,
            "label": band_label,
        },
        "narrowing_note": narrowing_note,
        "conflicts": conflict_kinds,
    }


def _band_info(region, context: dict, bbox=None) -> dict:
    """Сузилась ли полоса относительно априора региона."""

    prior = _region(_context_bbox(context)) or list(DEFAULT_REGION)
    band = _region(region)

    if not band:
        return {"narrowed": False, "label": BAND_PRIOR_LABEL}

    prior_box = _context_bbox(context)
    band_box = _bbox(bbox) or _bbox(region)

    if (
        prior_box
        and band_box
        and prior_box.get("lon_min") is not None
        and band_box.get("lon_min") is not None
    ):
        prior_area = (
            (prior_box["lat_max"] - prior_box["lat_min"])
            * (prior_box["lon_max"] - prior_box["lon_min"])
        )
        band_area = (
            (band_box["lat_max"] - band_box["lat_min"])
            * (band_box["lon_max"] - band_box["lon_min"])
        )
        narrowed = (
            band_area < prior_area - 1e-9
            and _overlap(band_box, prior_box) is not None
        )

        return {
            "narrowed": bool(narrowed),
            "label": BAND_NARROWED_LABEL if narrowed else BAND_PRIOR_LABEL,
        }

    prior_span = max(1e-6, prior[1] - prior[0])
    span = max(0.0, band[1] - band[0])
    narrowed = (
        span < prior_span - 1e-6
        and not (
            abs(band[0] - prior[0]) < 1e-6
            and abs(band[1] - prior[1]) < 1e-6
        )
    )

    return {
        "narrowed": bool(narrowed),
        "label": BAND_NARROWED_LABEL if narrowed else BAND_PRIOR_LABEL,
    }


def _geometry(
    region,
    time_window,
    source,
    extra_points=None,
    bbox=None,
    zones=None,
    intersection=None,
) -> dict:
    """Геометрия гипотезы: регион → полоса → зоны → точки-кандидаты."""

    points = list(extra_points) if extra_points else []

    if isinstance(source, dict):
        implies = source.get("implies") or {}
        lat = _number(implies.get("lat"), None)
        lon = _number(implies.get("lon"), None)

        if lat is not None and lon is not None:
            # Не дублировать, если точка уже в extra_points
            if not any(p.get("lat") == lat and p.get("lon") == lon for p in points):
                points.append({
                    "lat": lat,
                    "lon": lon,
                    "source": source.get("type") or "evidence",
                })

    return {
        "region": list(region) if region else None,
        "band": list(region) if region else None,
        "bbox": bbox,
        "time": list(time_window) if time_window else None,
        "points": points,
        "zones": list(zones or []),
        "intersection": intersection,
    }


def _top1_eligible(seed: dict) -> bool:
    """Непроверенный топоним не может занимать первое место."""

    source = seed.get("_evidence") or {}
    details = source.get("details") or {}

    if details.get("validation") == "unverified":
        return False

    return True


def _promote_eligible(items: list[dict]) -> list[dict]:
    """Поставить проверенную гипотезу выше непроверенного топонима."""

    if not items or items[0].get("top1_eligible", True):
        return items

    for index, item in enumerate(items[1:], start=1):
        if item.get("top1_eligible", True):
            return [item, *items[:index], *items[index + 1:]]

    return items


def _dedupe_checks(items: list[dict]) -> None:
    """Убрать одинаковые next_check: проверка привязана к улике."""

    seen: dict[str, int] = {}

    for item in items:
        check = str(item.get("next_check") or "").strip()
        count = seen.get(check, 0)
        seen[check] = count + 1

        if count:
            hint = str(
                item.get("statement")
                or item.get("rule_id")
                or "гипотеза"
            )[:80]
            item["next_check"] = f"{check} (для «{hint}»)"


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
