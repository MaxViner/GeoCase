"""Контракт улики: наблюдение + аналитическое следствие.

Каждая улика обязана нести:
- type, cluster_id, observed;
- implies (time/region/…);
- weight и orthogonal_group;
- next_check.

Если implies нет, улика остаётся нейтральной: движок её не
штрафует и не использует как поддержку.
"""

from __future__ import annotations

import calendar
from datetime import date, datetime

from app.config import DEFAULT_REGION
from app.core.engine.conclusions.evidence.clustering import assign_clusters
from app.services.visualAnalysisService.weakClues.species import bird_range, tree_range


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
    "region_code": "region_code",
    "sun": "sun",
    "architecture": "architecture",
    "water": "water",
    "ice": "ice",
    "signage": "signage",
    "infrastructure": "infra_style",
    "agro": "agro",
    "church": "church",
    "clothing": "clothing",
    "logging": "logging",
    "soil": "soil",
    "farm": "farm",
    "estate": "estate",
    "pheno_frame": "pheno_frame",
    "forest": "forest",
}

ORTHOGONAL_GROUP = {
    "phenology": "season",
    "bird": "season",
    "vegetation": "season",
    "landcover": "season",
    "tree_species": "flora",
    "historical_remnant": "history",
    "km_post": "infra",
    "km_post_match": "infra",
    "road_profile": "infra",
    "traffic_noise": "infra",
    "place_name": "toponym",
    "sign_text": "toponym",
    "brand": "toponym",
    "coordinates": "geo",
    "terrain": "geo",
    "water": "geo",
    "ice": "geo",
    "sound": "audio",
    "meta": "meta",
    "language": "text",
    "contact": "text",
    "transport": "text",
    "units": "text",
    "region_code": "region",
    "sun": "sun",
    "architecture": "culture",
    "signage": "culture",
    "infra_style": "infra",
    "agro": "geo",
    "church": "history",
    "clothing": "season",
    "logging": "geo",
    "soil": "geo",
    "farm": "culture",
    "estate": "history",
    "pheno_frame": "season",
    "forest": "flora",
}

def _parse_date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()

    if isinstance(value, date):
        return value

    text = str(value or "").strip()[:10]

    if not text:
        return None

    try:
        return date.fromisoformat(text)

    except ValueError:
        return None


def build_context(profile: dict | None = None, duration: float = 0.0) -> dict:
    profile = profile or {}
    created_at = profile.get("created_at")
    parsed = _parse_date(created_at)
    year = parsed.year if parsed else date.today().year
    region = profile.get("region") or DEFAULT_REGION

    return {
        "created_at": created_at,
        "season": profile.get("season"),
        "year": year,
        "region": list(region) if isinstance(region, (list, tuple)) else region,
        "region_explicit": bool(profile.get("region")),
        "countries": profile.get("countries") or [],
        # Дата файла — только верхняя граница окна съёмки, а не
        # подтверждение сезона или места: видео может быть монтажом.
        "time_window": None,
        "duration": float(duration or 0.0),
        # Необязательная плотность дорог по трём полосам региона:
        # используется fallback_priors, если OSM-выгрузка доступна.
        "road_density": profile.get("road_density"),
    }


def _region(value):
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


def _month_window(months, year: int):
    if not isinstance(months, (list, tuple)) or len(months) < 2:
        return None

    try:
        first = int(months[0])
        last = int(months[1])

    except (TypeError, ValueError):
        return None

    first = max(1, min(12, first))
    last = max(1, min(12, last))

    if last < first:
        first, last = last, first

    last_day = calendar.monthrange(year, last)[1]

    return [
        date(year, first, 1).isoformat(),
        date(year, last, last_day).isoformat(),
    ]


def _time_from_details(details: dict, context: dict):
    window = details.get("date_window")

    if isinstance(window, (list, tuple)) and len(window) >= 2:
        if window[0] and window[1]:
            return [str(window[0]), str(window[1])]

    months = details.get("months")

    if months:
        return _month_window(months, int(context.get("year") or date.today().year))

    created = _parse_date(details.get("created_at") or context.get("created_at"))

    if created:
        return [created.isoformat(), created.isoformat()]

    return None


def _season_window(season, year: int):
    """Широкое окно сезона по словесному описанию сцены."""

    text = str(season or "").casefold()

    if not text:
        return None

    if "зим" in text or "снег" in text:
        return [
            date(year, 1, 1).isoformat(),
            date(year, 2, 28).isoformat(),
        ]

    if "лет" in text or "вегетац" in text:
        return [
            date(year, 6, 1).isoformat(),
            date(year, 8, 31).isoformat(),
        ]

    if "осен" in text:
        return [
            date(year, 9, 1).isoformat(),
            date(year, 11, 30).isoformat(),
        ]

    if "весн" in text:
        return [
            date(year, 3, 1).isoformat(),
            date(year, 5, 31).isoformat(),
        ]

    return None


def _implies(
    kind: str,
    details: dict,
    context: dict,
) -> dict:
    kind = str(kind or "")
    details = details or {}
    implies: dict = {}

    if kind == "coordinates":
        try:
            latitude = float(details.get("latitude"))
            longitude = float(details.get("longitude"))

        except (TypeError, ValueError):
            return {}

        implies.update({
            "lat": latitude,
            "lon": longitude,
            "region": [latitude - 0.05, latitude + 0.05],
            "time": context.get("time_window"),
            "notes": f"GPS {latitude:.5f}, {longitude:.5f}",
        })

    elif kind == "phenology":
        implies.update({
            "phase": details.get("phase"),
            "leaf_pct": details.get("leaf_pct"),
            "region": _region(details.get("latitude_band")),
            "time": _time_from_details(details, context),
            "notes": (
                f"фаза {details.get('phase')}, "
                f"листва ≈{details.get('leaf_pct')}%"
            ),
        })

    elif kind == "bird_species":
        implies.update({
            "species": details.get("scientific"),
            "region": (
                _region(details.get("latitude_band"))
                or bird_range(details.get("scientific"))
            ),
            "time": _time_from_details(details, context),
            "notes": details.get("label_ru") or details.get("scientific"),
        })

    elif kind == "tree_species":
        from app.services.visualAnalysisService.weakClues.ranges import range_geometry

        geom = range_geometry(details.get("scientific"))
        implies.update({
            "species": details.get("scientific"),
            "region": (
                _region(details.get("latitude_band"))
                or (
                    [geom["geometry"]["lat_min"], geom["geometry"]["lat_max"]]
                    if geom and geom["kind"] == "band"
                    else None
                )
                or tree_range(details.get("scientific"))
                or context.get("region")
            ),
            "time": _time_from_details(details, context),
            "notes": details.get("label_ru") or details.get("scientific"),
        })
        # Полигонный ареал индикатора (виноградник и т. п.) — в details.zone.
        if geom and geom["kind"] == "polygon":
            implies["zone"] = {
                "kind": "polygon",
                "geometry": geom["geometry"],
                "source_table": geom.get("source_table"),
            }

    elif kind == "sun":
        band = _region(details.get("latitude_band"))
        implies.update({
            "region": band,
            "notes": (
                f"солнце: высота {details.get('altitude_deg')}, "
                f"азимут {details.get('azimuth_deg')}"
                + (
                    f", широта ≈{band[0]:g}–{band[1]:g}"
                    if band
                    else ""
                )
            )[:200],
        })

    elif kind == "region_code":
        bbox = details.get("zone_geometry")
        region = None

        if isinstance(bbox, dict) and bbox.get("coordinates"):
            ring = bbox["coordinates"][0]
            lats = [p[1] for p in ring]
            lons = [p[0] for p in ring]
            region = [min(lats), max(lats), min(lons), max(lons)]

        implies.update({
            "region": region or _region(details.get("bbox")),
            "notes": (
                f"{details.get('subject') or 'регион'}: "
                f"{details.get('region_code') or details.get('postal_code') or ''}"
            ),
        })

    elif kind == "architecture":
        zone = details.get("zone") or {}
        band = zone.get("geometry") if isinstance(zone, dict) else None
        implies.update({
            "region": (
                [band["lat_min"], band["lat_max"]]
                if isinstance(band, dict)
                and "lat_min" in band and "lat_max" in band
                else context.get("region")
            ),
            "notes": zone.get("label") if isinstance(zone, dict) else None,
        })

    elif kind in ("water", "ice"):
        # Tier 2 (4.4 вода, 4.3 лёд): зона уже в details.zone или
        # implies.zone; region — из полосы/полигона канала.
        zone = details.get("zone") or {}
        band = zone.get("geometry") if isinstance(zone, dict) else None
        implies.update({
            "region": (
                [band["lat_min"], band["lat_max"]]
                if isinstance(band, dict)
                and "lat_min" in band and "lat_max" in band
                else _region(details.get("latitude_band"))
                or context.get("region")
            ),
            "notes": zone.get("label") if isinstance(zone, dict) else (
                "вода подтверждена маской и цветом"
                if kind == "water"
                else "лёд на воде"
            ),
        })
        if isinstance(zone, dict) and zone.get("kind"):
            implies["zone"] = zone

    elif kind == "historical_remnant":
        implies.update({
            "region": context.get("region"),
            "time": details.get("abandoned_window"),
            "notes": (
                details.get("note")
                or "дерево в контуре строения: длительное запустение"
            ),
        })

    elif kind == "km_post":
        implies.update({
            "road_ref": details.get("road_ref"),
            "km": details.get("km"),
            "notes": (
                f"дорога {details.get('road_ref') or '—'}, "
                f"{details.get('km')} км"
            ),
        })

    elif kind == "km_post_match":
        implies.update({
            "road_ref": details.get("road_ref"),
            "km": details.get("km"),
            "region": _region(details.get("region")),
            "time": _time_from_details(details, context),
            "notes": (
                f"км-столб {details.get('road_ref') or '—'}, "
                f"{details.get('km')} км сопоставлен с OSM"
            ),
        })

    elif kind == "road_noise":
        implies.update({
            "class": details.get("road_class"),
            "notes": f"акустический класс: {details.get('road_class')}",
        })

    elif kind == "road_geometry":
        implies.update({
            "class": "road",
            "notes": "геометрия дороги",
        })

    elif kind == "road_shape":
        implies.update({
            "class": str(details.get("road_class") or "местная"),
            "junction": bool(details.get("junction")),
            "profile": str(details.get("profile") or ""),
            "notes": (
                f"форма дороги: {details.get('profile') or 'насыпь/выемка'}"
                + (", примыкание" if details.get("junction") else "")
            ),
        })

    elif kind == "settlement_trace":
        implies.update({
            "region": context.get("region"),
            "site_type": str(details.get("site_type") or "clearing"),
            "house_count": details.get("house_count"),
            "notes": (
                f"следы бывшего поселения: {details.get('site_type') or 'поляна'}"
                + (
                    f", {details['house_count']} дворов на старой карте"
                    if details.get("house_count")
                    else ""
                )
            ),
        })

    elif kind == "flora":
        implies.update({
            "species": str(details.get("species") or "birch_mixed"),
            "region": context.get("region"),
            "notes": f"порода леса: {details.get('species') or 'берёзово-смешанный'}",
        })

    elif kind in ("visual_profile", "scene_profile"):
        profile = details.get("profile") or {}
        # Сезон даёт только сцена. Дата файла не подменяет сезон:
        # иначе монтаж из разных съёмок получил бы ложное окно.
        season = profile.get("season")
        implies.update({
            "region": context.get("region"),
            # Сезон даёт сцена, а не дата файла. Если сезон не
            # распознан, улика остаётся нейтральной по времени.
            "time": (
                _season_window(
                    season,
                    int(context.get("year") or date.today().year),
                )
                or context.get("time_window")
            ),
            "notes": (
                f"сезон {season}; "
                f"ландшафт {', '.join(profile.get('landscape') or [])}"
            )[:240],
        })

    elif kind == "created_at":
        implies.update({
            "region": context.get("region"),
            "time": _time_from_details(details, context),
            "notes": f"дата файла {details.get('created_at')}",
        })

    elif kind in ("place_mention", "address"):
        implies.update({
            "text": details.get("place") or "",
            "notes": details.get("place") or "",
        })

    elif kind == "sound_event":
        implies.update({
            "region": context.get("region"),
            "notes": (
                f"звук: {details.get('label') or ''}"
            ),
        })

    elif kind in (
        "signage", "infrastructure", "agro", "church", "clothing",
        "logging", "soil", "farm", "estate", "pheno_frame", "forest",
    ):
        zone = details.get("zone") or {}
        band = zone.get("geometry") if isinstance(zone, dict) else None
        region = None

        if isinstance(band, dict):
            if "lat" in band and "lon" in band:
                implies.update({
                    "lat": band["lat"],
                    "lon": band["lon"],
                    "region": [band["lat"] - 0.05, band["lat"] + 0.05],
                })
            elif "lat_min" in band and "lat_max" in band:
                region = [band["lat_min"], band["lat_max"]]
                if "lon_min" in band and "lon_max" in band:
                    region.extend([band["lon_min"], band["lon_max"]])

        implies.update({
            "region": region or context.get("region"),
            "time": zone.get("time_window") if isinstance(zone, dict) else None,
            "notes": zone.get("label") if isinstance(zone, dict) else None,
        })

        if isinstance(zone, dict) and zone.get("kind"):
            implies["zone"] = zone

    elif kind == "audio_profile":
        implies.update({
            "notes": details.get("environment") or "акустический фон",
        })

    elif kind == "repetition":
        implies.update({
            "text": details.get("text") or "",
            "notes": "повторяющаяся надпись",
        })

    return {key: value for key, value in implies.items() if value is not None}


def _next_check(kind: str, details: dict, implies: dict) -> str:
    kind = str(kind or "")

    if kind == "coordinates":
        return "открыть точку на карте и сверить с кадром"

    if kind == "km_post":
        ref = implies.get("road_ref") or "дорогу"
        km = implies.get("km")

        if km is not None:
            return f"найти {ref}, {km:g} км на карте и сверить с одометрией"

        return f"найти {ref} на карте и привязать километр"

    if kind == "phenology":
        window = implies.get("time") or []
        window_text = (
            f"{window[0]}…{window[1]}"
            if len(window) >= 2
            else "феноокно"
        )

        return f"сверить {window_text} с датой файла и фенотаблицей ЦФО"

    if kind == "bird_species":
        return (
            f"проверить ареал {implies.get('species') or 'вида'} "
            "и окно месяцев"
        )

    if kind == "tree_species":
        return (
            f"проверить ареал {implies.get('species') or 'породы'} "
            "по лесоустроительным материалам"
        )

    if kind == "historical_remnant":
        return (
            "сверить с историческими картами и кадастром, "
            "проверить отсутствие живой застройки в кандидатах"
        )

    if kind == "km_post_match":
        return (
            "проверить точку км-столба на карте и сверить "
            "с соседними кадрами"
        )

    if kind in ("road_noise", "road_geometry"):
        return (
            "сопоставить класс дороги с кандидатами "
            "по км-столбам и топонимам"
        )

    if kind == "road_shape":
        return (
            "сверить форму дороги (насыпь, выемка, примыкание) "
            "со спутником и старой картой: совпадает ли трасса "
            "с современной или прошла по краю бывшей улицы"
        )

    if kind == "settlement_trace":
        return (
            "найти на исторической карте деревню/урочище с этим числом "
            "дворов у дороги с примыканием; сверить поляну на спутнике"
        )

    if kind == "flora":
        return (
            "уточнить породу леса по лесоустроительным материалам "
            "и отбросить районы с иным типом растительности"
        )

    if kind in ("place_mention", "address"):
        return "найти топоним на карте и в списках населённых мест"

    if kind in ("visual_profile", "scene_profile"):
        return "сопоставить ландшафт и сезон с кандидатами"

    if kind == "sound_event":
        return "сверить звук с ближайшими объектами: церковь, дорога, вода"

    if kind in ("created_at", "temporal_conflict"):
        return "проверить дату и устройство по метаданным"

    if kind == "logging":
        return (
            "сверить сезон лесозаготовки с датой файла и найти "
            "штабеля/раскорчёвку у дороги на спутнике"
        )

    if kind == "soil":
        return "сверить тип грунта обочины с почвенной картой района"

    if kind == "farm":
        return (
            "сверить марку застройки (город/село) с плотностью "
            "населённых мест на карте"
        )

    if kind == "estate":
        return (
            "сверить тип усадьбы и парк с каталогом усадеб и "
            "историческими картами"
        )

    if kind == "pheno_frame":
        return "сверить окно фенометки по кадрам с датой съёмки и фенотаблицей"

    return "сверить улику с соседними кадрами и картой"


def to_evidence(
    item: dict,
    *,
    cluster_id: str,
    context: dict,
) -> dict:
    kind = str(item.get("kind") or item.get("type") or "other")
    type_name = TYPE_MAP.get(kind, kind)
    details = item.get("details") or {}
    observed = (
        item.get("observed")
        or item.get("text")
        or item.get("label")
        or kind
    )
    implies = item.get("implies")

    if not isinstance(implies, dict):
        implies = _implies(kind, details, context)

    try:
        weight = float(item.get("weight") or item.get("confidence") or 0.3)

    except (TypeError, ValueError):
        weight = 0.3

    return {
        "type": type_name,
        "cluster_id": item.get("cluster_id") or cluster_id,
        "observed": str(observed)[:500],
        "implies": implies,
        "weight": round(max(0.05, min(1.0, weight)), 3),
        "orthogonal_group": (
            item.get("orthogonal_group")
            or ORTHOGONAL_GROUP.get(type_name, "misc")
        ),
        "next_check": (
            item.get("next_check")
            or _next_check(kind, details, implies)
        ),
    }


def enrich_evidence(
    evidence: list[dict],
    duration: float = 0.0,
    profile: dict | None = None,
) -> list[dict]:
    """Добавить контрактные поля каждой улике, сохранив исходные."""

    context = build_context(profile, duration)
    clusters = assign_clusters(evidence, duration)
    enriched = []

    for item, cluster_id in zip(evidence, clusters):
        contract = to_evidence(
            item,
            cluster_id=cluster_id,
            context=context,
        )
        enriched.append({**item, **contract})

    return enriched


def ensure_contract(
    evidence: list[dict],
    duration: float = 0.0,
    profile: dict | None = None,
) -> list[dict]:
    """Обогатить только те улики, у которых ещё нет контракта."""

    if all(
        isinstance(item.get("implies"), dict)
        and item.get("cluster_id")
        and item.get("orthogonal_group")
        for item in evidence
    ):
        return evidence

    return enrich_evidence(evidence, duration, profile)


__all__ = [
    "DEFAULT_REGION",
    "ORTHOGONAL_GROUP",
    "TYPE_MAP",
    "build_context",
    "enrich_evidence",
    "ensure_contract",
    "to_evidence",
]
