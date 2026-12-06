"""Сбор слабых гео-улик из результатов стадий.

Фасад для location_evidence и summarize: берёт уже посчитанные
результаты visual_analysis и audio_structure, добавляет
фенологию, BirdNET, километровые столбы, дорожный шум и
(если есть) солнце/тени. Ничего не считает заново и не ходит в
сеть.
"""

from __future__ import annotations

from app.services.visualAnalysisService.weakClues import (
    sound_bio,
)
from app.services.visualAnalysisService.weakClues import aggregation, birdnet, hydro, infrastructure, landcover, phenology, relief, site_clues, snow_ice

STACK_READING_KEYS = (
    "stacked_readings",
    "km_posts",
    "ocr_stack",
)


def collect_weak_clues(
    stages: dict,
    duration: float = 0.0,
) -> list[dict]:
    """Все слабые улики из готовых стадий."""

    visual = (
        stages.get("visual_analysis", {})
        .get("result", {})
    )
    audio = (
        stages.get("audio_structure", {})
        .get("result", {})
    )
    metadata = stages.get("metadata", {}).get("result", {})
    created_at = metadata.get("created_at")

    clues: list[dict] = []

    clues.extend(_phenology_clues(visual, created_at, duration))
    clues.extend(_bloom_clues(visual, created_at, duration))
    clues.extend(_bird_clues(audio, duration))
    clues.extend(_km_post_clues(visual, duration))
    clues.extend(_road_noise_clues(audio, duration))
    clues.extend(_sun_clues(visual, duration))
    clues.extend(_site_clues(visual, duration))
    clues.extend(_hydro_clues(visual, duration))

    # Tier 2 (TZ 4.1–4.5): лёд, покров, биоиндикаторы, рельеф.
    clues.extend(_ice_clues(visual, created_at, duration))
    clues.extend(_landcover_clues(visual, duration))
    clues.extend(_relief_clues(visual, duration))
    clues.extend(_sound_bio_clues(audio, visual, created_at, duration))

    # Tier 3 (TZ 5.1–5.5): знаки, инфраструктура, агро, храмы, одежда.
    clues.extend(_signage_clues(visual, duration))
    clues.extend(_infra_clues(visual, duration))
    clues.extend(_agro_clues(visual, duration))
    clues.extend(_church_clues(stages, visual, created_at, duration))
    clues.extend(_clothing_clues(visual, created_at, duration))

    # Раздел 6 (TZ 6.1–6.10): лесозаготовка, грунт, ферма, усадьбы, фено-марки, лес.
    clues.extend(_logging_clues(visual, created_at, duration))
    clues.extend(_soil_clues(visual, duration))
    clues.extend(_farm_clues(visual, duration))
    clues.extend(_estate_clues(stages, visual, created_at, duration))
    clues.extend(_pheno_frame_clues(visual, created_at, duration))
    clues.extend(_forest_clues(visual, duration))

    return [
        item
        for item in clues
        if isinstance(item, dict) and item.get("kind")
    ]


def _phenology_clues(
    visual: dict,
    created_at,
    duration: float,
) -> list[dict]:
    result = visual.get("phenology")

    if isinstance(result, dict) and result.get("clue"):
        clue = dict(result["clue"])
        window = (clue.get("details") or {}).get(
            "date_window",
        ) or [None, None]

        clues = [clue]
        conflict = phenology.temporal_conflict_clue(
            {
                "start": window[0],
                "end": window[1],
            },
            created_at,
            duration,
        )

        if conflict:
            clues.append(conflict)

        return clues

    frames = [
        frame
        for frame in (visual.get("frames") or [])
        # Кадр без разметки сцены считаем сценой: старые прогоны и
        # синтетические кадры не должны терять фенологию.
        if (frame.get("scene") or {}).get("kind") != "macro"
    ]

    if not frames:
        return []

    latitude = _latitude_hint(visual)
    season_hint = (
        "summer"
        if any(
            item.get("kind") == "summer_25"
            for item in visual.get("speech_claims") or []
        )
        else None
    )
    analyzed = phenology.analyze_frames(
        frames,
        created_at=created_at,
        latitude=latitude,
        season_hint=season_hint,
    )
    clue = analyzed.get("clue")

    if not clue:
        return []

    clues = [clue]
    window = clue["details"].get("date_window") or [None, None]
    conflict = phenology.temporal_conflict_clue(
        {
            "start": window[0],
            "end": window[1],
        },
        created_at,
        duration,
    )

    if conflict:
        clues.append(conflict)

    return clues


def _flower_shares(visual: dict) -> dict:
    """Медианные доли цветочных масок по кадрам (или из метрик)."""

    import statistics

    keys = ("flower_white", "flower_yellow", "flower_pink")
    frames = visual.get("frames") or []
    shares: dict = {}

    for key in keys:
        values = [
            float(frame["metrics"][key])
            for frame in frames
            if isinstance(frame, dict)
            and isinstance(frame.get("metrics"), dict)
            and frame["metrics"].get(key) is not None
        ]

        if values:
            shares[key] = statistics.median(values)

        else:
            metrics = visual.get("metrics") or {}
            value = metrics.get(key)

            if value is not None:
                shares[key] = float(value)

    return shares


def _bloom_clues(
    visual: dict,
    created_at,
    duration: float,
) -> list[dict]:
    """Видовые фено-улики по цветочным маскам (ТЗ 3.3).

    Белая/жёлтая/розовая масса цветов + дата → узкая curve-зона
    по фенотаблице видов. Сильнее сужает широту, чем общая фаза.
    """

    shares = _flower_shares(visual)

    if not shares:
        return []

    from app.services.visualAnalysisService.weakClues.pheno_species import (
        bloom_hint_from_metrics,
        species_curve_zone,
    )

    hints = bloom_hint_from_metrics(shares, created_at)
    clues: list[dict] = []

    for hint in hints:
        zone = species_curve_zone(
            hint["species"],
            hint["phase"],
            created_at,
            confidence=hint["confidence"],
        )

        if not zone:
            continue

        clues.append({
            "kind": "phenology",
            "label": f"Цветение: {hint['label_ru']}",
            "text": (
                f"{hint['label_ru']}, фаза {hint['phase']}: "
                f"широта {zone['geometry']['band']['lat_min']:g}–"
                f"{zone['geometry']['band']['lat_max']:g}°"
            ),
            "confidence": hint["confidence"],
            "country_hints": {"RU": 0.5},
            "start": 0.0,
            "end": float(duration),
            "artifact": None,
            "frame_artifact": None,
            "details": {
                "origin": "bloom",
                "species": hint["species"],
                "phase": hint["phase"],
                "flower_shares": shares,
                "zone": zone,
                "latitude_band": [
                    zone["geometry"]["band"]["lat_min"],
                    zone["geometry"]["band"]["lat_max"],
                ],
                "date_window": zone["time_window"],
            },
        })

    return clues


def _latitude_hint(visual: dict) -> float | None:
    sun = visual.get("sun") or {}

    for key in ("latitude", "latitude_hint", "lat"):
        value = sun.get(key)

        if value is not None:
            try:
                return float(value)

            except (TypeError, ValueError):
                continue

    return None


def _bird_clues(
    audio: dict,
    duration: float,
) -> list[dict]:
    if audio.get("bird_clues"):
        return list(audio["bird_clues"])

    detections = audio.get("bird_species") or []

    if not detections:
        return []

    return birdnet.species_clues(detections, duration)


def _km_post_clues(
    visual: dict,
    duration: float,
) -> list[dict]:
    clues = []

    if visual.get("km_post_clues"):
        return list(visual["km_post_clues"])

    for key in STACK_READING_KEYS:
        for item in visual.get(key) or []:
            if not isinstance(item, dict):
                continue

            text = item.get("text") or item.get("value")

            if not text:
                continue

            clue = infrastructure.km_post_clue(
                text,
                confidence=float(item.get("confidence") or 0.7),
                timestamp=float(item.get("timestamp") or 0.0),
                artifact=item.get("artifact"),
                frame_artifact=item.get("frame_artifact"),
            )

            if clue:
                clues.append(clue)

    return clues


def _road_noise_clues(
    audio: dict,
    duration: float,
) -> list[dict]:
    profile = audio.get("profile") or {}
    clue = infrastructure.road_noise_clue(
        profile,
        duration=duration,
    )

    return [clue] if clue else []


def _sun_clues(
    visual: dict,
    duration: float,
) -> list[dict]:
    sun = visual.get("sun") or {}

    if not sun:
        return []

    azimuth = sun.get("azimuth_deg")
    altitude = sun.get("altitude_deg")

    if azimuth is None and altitude is None:
        return []

    latitude = sun.get("latitude_hint")
    created_at = sun.get("date") or sun.get("created_at")
    text = "Солнце/тени:"

    if azimuth is not None:
        text += f" азимут {float(azimuth):.0f}°"

    if altitude is not None:
        text += f", высота {float(altitude):.0f}°"

    if latitude is not None:
        text += f", широта ≈{float(latitude):.1f}°"

    # P1 (TZ 3.1): обратная задача — высота + азимут + дата → полоса
    # широт. Зона заводится только когда есть высота: без неё решение
    # неединственно. Обратная задача требует азимут СОЛНЦА; если дана
    # только тень, переводим (sun = shadow + 180).
    zone = None
    sun_azimuth = azimuth

    if sun_azimuth is None and sun.get("shadow_azimuth_deg") is not None:
        try:
            sun_azimuth = (float(sun.get("shadow_azimuth_deg")) + 180.0) % 360.0
        except (TypeError, ValueError):
            sun_azimuth = None

    if altitude is not None:
        from app.services.visualAnalysisService.weakClues.solar import sun_zone

        zone = sun_zone(created_at, altitude, sun_azimuth)

    details = {
        "azimuth_deg": azimuth,
        "altitude_deg": altitude,
        "latitude_hint": latitude,
        "origin": "sun",
    }

    # Азимут тени — для финальной азимут-проверки кандидатов
    # (ТЗ 6.10): solar.azimuth_consistency(road_azimuth, shadow).
    if azimuth is not None:
        try:
            details["shadow_azimuth_deg"] = round(
                (float(azimuth) + 180.0) % 360.0, 1
            )
        except (TypeError, ValueError):
            pass

    if zone:
        details["zone"] = zone
        details["latitude_band"] = [
            zone["geometry"]["lat_min"],
            zone["geometry"]["lat_max"],
        ]

    return [{
        "kind": "sun",
        "label": "Положение солнца",
        "text": text,
        "confidence": float(sun.get("confidence") or 0.4),
        "country_hints": {},
        "start": 0.0,
        "end": float(duration),
        "artifact": None,
        "frame_artifact": None,
        "details": details,
    }]


def _site_clues(
    visual: dict,
    duration: float,
) -> list[dict]:
    """Следы поселения, форма дороги и порода леса из гео-улик.

    Работает только на сводке unique_geo_clues: новые классы из
    dictionary.py (насыпь, примыкание, валуны, заросшая площадка,
    берёзово-смешанный лес) не должны появляться из воздуха.
    """

    return site_clues.clues_from_geo(
        visual.get("unique_geo_clues") or [],
        duration,
    )


def _hydro_clues(
    visual: dict,
    duration: float,
) -> list[dict]:
    """4.4 Вода как геометрия места: река + ширина + тропинка.

    Вода приходит из пиксельной улики (маска + метрика), а не из
    подписи детектора. Улика несёт поисковый интервал ширины и
    признак параллельной тропинки для карты и формулировки гипотезы.
    """

    clue = hydro.build_hydro_clue(visual, duration)

    return [clue] if clue else []


def _ice_clues(
    visual: dict,
    created_at,
    duration: float,
) -> list[dict]:
    """4.3 Снег/лёд: метрика ice + жёсткий конфликт лето → zone_conflict."""

    frames = visual.get("frames") or []
    if not frames:
        return []

    # Берём среднюю метрику ice по всем кадрам.
    total_ice = 0.0
    total_snow = 0.0
    count = 0

    for frame in frames:
        metrics = (frame.get("metrics") or {})
        total_ice += float(metrics.get("ice") or 0.0)
        total_snow += float(metrics.get("snow") or 0.0)
        count += 1

    if count == 0:
        return []

    avg_ice = total_ice / count
    avg_snow = total_snow / count

    # Конфликт: лёд/снег + летняя дата → hard zone_conflict.
    from app.services.visualAnalysisService.weakClues.snow_ice import (
        ice_summer_conflict,
        ice_zone,
        has_ice,
        has_snow,
    )

    conflict = ice_summer_conflict({"ice": avg_ice, "snow": avg_snow}, created_at)

    if conflict:
        return [{
            "kind": "ice",
            "label": conflict["label"],
            "text": f"Конфликт: {conflict['label']} (лёд/снег + летняя дата)",
            "confidence": conflict["confidence"],
            "country_hints": {},
            "start": 0.0,
            "end": float(duration),
            "artifact": None,
            "frame_artifact": None,
            "details": {
                "origin": "ice_snow",
                "zone": conflict,
                "avg_ice": round(avg_ice, 1),
                "avg_snow": round(avg_snow, 1),
            },
        }]

    # Мягкая зона льда (вне лета).
    if has_ice({"ice": avg_ice}):
        zone = ice_zone({"ice": avg_ice}, created_at)

        if zone:
            return [{
                "kind": "ice",
                "label": zone.get("label", "Лёд на воде"),
                "text": f"Лёд на воде: ≈{avg_ice:.1f}% площади (сезонный)",
                "confidence": 0.5,
                "country_hints": {},
                "start": 0.0,
                "end": float(duration),
                "artifact": None,
                "frame_artifact": None,
                "details": {
                    "origin": "ice_snow",
                    "zone": zone,
                    "avg_ice": round(avg_ice, 1),
                    "avg_snow": round(avg_snow, 1),
                },
            }]

    return []


def _landcover_clues(
    visual: dict,
    duration: float,
) -> list[dict]:
    """4.1 Ландшафт ∩ покров: классы покрова со сцены → zone."""

    landscape = visual.get("landscape") or []
    frames = visual.get("frames") or []

    if not landscape and not frames:
        return []

    # Собираем метрики по всем кадрам (средние).
    metrics: dict[str, float] = {}
    for frame in frames:
        fm = frame.get("metrics") or {}
        for k, v in fm.items():
            if isinstance(v, (int, float)):
                metrics[k] = metrics.get(k, 0.0) + float(v)

    if metrics:
        for k in metrics:
            metrics[k] = round(metrics[k] / len(frames), 1)

    from app.services.visualAnalysisService.weakClues.landcover import landcover_zone

    zone = landcover_zone(
        labels=landscape,
        metrics=metrics,
        confidence=0.5,
    )

    if not zone:
        return []

    return [{
        # Покров — это растительность/ландшафт, а не вода. Раньше
        # kind="water" создавал ложную водную улику и водную зону.
        "kind": "landcover",
        "label": zone["label"],
        "text": f"Покров: {zone['implies'].get('notes', '')}",
        "confidence": zone["confidence"],
        "country_hints": {},
        "start": 0.0,
        "end": float(duration),
        "artifact": None,
        "frame_artifact": None,
        "details": {
            "origin": "landcover",
            "zone": zone,
            "landscape": landscape,
        },
    }]


def _relief_clues(
    visual: dict,
    duration: float,
) -> list[dict]:
    """4.2 Рельеф: плоский горизонт → зона равнинного рельефа."""

    frames = visual.get("frames") or []
    if not frames:
        return []

    metrics: dict[str, float] = {}
    for frame in frames:
        fm = frame.get("metrics") or {}
        for k, v in fm.items():
            if isinstance(v, (int, float)):
                metrics[k] = metrics.get(k, 0.0) + float(v)

    if metrics:
        for k in metrics:
            metrics[k] = round(metrics[k] / len(frames), 1)

    from app.services.visualAnalysisService.weakClues.relief import relief_zone

    zone = relief_zone(
        metrics,
        scene_classes=visual.get("landscape") or [],
    )

    if not zone:
        return []

    return [{
        "kind": "terrain",
        "label": zone["label"],
        "text": f"Рельеф: {zone['implies'].get('notes', '')}",
        "confidence": zone["confidence"],
        "country_hints": {},
        "start": 0.0,
        "end": float(duration),
        "artifact": None,
        "frame_artifact": None,
        "details": {
            "origin": "relief",
            "zone": zone,
        },
    }]


def _sound_bio_clues(
    audio: dict,
    visual: dict,
    created_at,
    duration: float,
) -> list[dict]:
    """4.5 Звук-биоиндикаторы: детекции → зона с воротами по сцене."""

    from datetime import date

    events = audio.get("sound_events") or []

    if not events:
        return []

    # Определяем месяц съёмки.
    month = None
    if isinstance(created_at, str):
        try:
            month = date.fromisoformat(created_at[:10]).month
        except (ValueError, TypeError):
            pass

    landscape = visual.get("landscape") or []

    from app.services.visualAnalysisService.weakClues.sound_bio import (
        bio_zones_from_sounds,
    )

    zones, rejected = bio_zones_from_sounds(
        events,
        month=month,
        scene_classes=landscape,
    )

    clues = []

    for zone in zones:
        clues.append({
            "kind": "sound",
            "label": zone["label"],
            "text": zone["implies"].get("notes", zone["label"]),
            "confidence": zone["confidence"],
            "country_hints": {},
            "start": 0.0,
            "end": float(duration),
            "artifact": None,
            "frame_artifact": None,
            "details": {
                "origin": "sound_bio",
                "zone": zone,
            },
        })

    return clues


def _geo_labels(visual: dict, clue_type: str) -> list[str]:
    """Метки детектора заданного типа из сводки гео-улик."""

    labels: list[str] = []

    for item in visual.get("unique_geo_clues") or []:
        if not isinstance(item, dict):
            continue

        if str(item.get("type") or "") != clue_type:
            continue

        label = str(item.get("label") or "")

        if label:
            labels.append(label)

    return labels


def _zone_clues(kind: str, zones, duration: float, origin: str) -> list[dict]:
    """Список zone-словарей → улики контрактного вида."""

    clues = []

    for zone in zones or []:
        if not isinstance(zone, dict):
            continue

        clues.append({
            "kind": kind,
            "label": zone.get("label") or kind,
            "text": (zone.get("implies") or {}).get("notes") or zone.get("label") or kind,
            "confidence": float(zone.get("confidence") or 0.0),
            "country_hints": {},
            "start": 0.0,
            "end": float(duration),
            "artifact": None,
            "frame_artifact": None,
            "details": {
                "origin": origin,
                "zone": zone,
            },
        })

    return clues


def _localization_center(stages: dict) -> tuple | None:
    """Координаты лучшего кандидата/центра карты (для point-каналов)."""

    result = (stages.get("map_localization") or {}).get("result") or {}

    coords = result.get("coordinates")

    if isinstance(coords, dict):
        lat = coords.get("lat")
        lon = coords.get("lon")

        if lat is not None and lon is not None:
            try:
                return (float(lat), float(lon))
            except (TypeError, ValueError):
                pass

    best = None

    for cand in result.get("candidates") or []:
        if not isinstance(cand, dict):
            continue

        try:
            lat = float(cand.get("lat"))
            lon = float(cand.get("lon"))
        except (TypeError, ValueError):
            continue

        conf = float(cand.get("confidence") or 0.0)

        if best is None or conf > best[0]:
            best = (conf, (lat, lon))

    return best[1] if best else None


def _signage_clues(visual: dict, duration: float) -> list[dict]:
    """5.1 Стили знаков → band-зоны страна/регион."""

    from app.services.visualAnalysisService.weakClues.signage import sign_zones

    labels = _geo_labels(visual, "signage")

    return _zone_clues("signage", sign_zones(labels), duration, "signage")


def _infra_clues(visual: dict, duration: float) -> list[dict]:
    """5.2 Признаки инфраструктуры → пояса."""

    from app.services.visualAnalysisService.weakClues.infra_belts import infrastructure_zones

    labels = _geo_labels(visual, "infrastructure")

    return _zone_clues(
        "infrastructure",
        infrastructure_zones(labels),
        duration,
        "infrastructure",
    )


def _agro_clues(visual: dict, duration: float) -> list[dict]:
    """5.3 Агропейзаж → band-зоны."""

    from app.services.visualAnalysisService.weakClues.agro import agro_zones

    labels = _geo_labels(visual, "agro_pattern")

    return _zone_clues("agro", agro_zones(labels), duration, "agro")


def _church_clues(
    stages: dict,
    visual: dict,
    created_at,
    duration: float,
) -> list[dict]:
    """5.4 Храмы: метки стиля + центр candidates → point-зона.

    Сеть здесь не зовём (принцип collect_weak_clues): Overpass-
    подтверждение датировкой живёт в churches._overpass_churches
    и вызывается сетевыми стадиями. Без координат канала нет.
    """

    from app.services.visualAnalysisService.weakClues.churches import churches_zone

    labels = _geo_labels(visual, "church")

    if not labels:
        return []

    zone = churches_zone(
        labels=labels,
        center=_localization_center(stages),
        created_at=created_at,
    )

    return _zone_clues("church", [zone] if zone else [], duration, "church")


def _clothing_clues(visual: dict, created_at, duration: float) -> list[dict]:
    """5.5 Одежда → температурная полоса × сезонное окно."""

    from app.services.visualAnalysisService.weakClues.clothing import clothing_zones

    labels = _geo_labels(visual, "clothing")

    return _zone_clues(
        "clothing",
        clothing_zones(labels, created_at),
        duration,
        "clothing",
    )


def _logging_clues(visual: dict, created_at, duration: float) -> list[dict]:
    """6.1 Лесозаготовка: штабеля/раскорчёвка → band + сезонное окно."""

    from app.services.visualAnalysisService.weakClues.logging import logging_zones

    labels = _geo_labels(visual, "logging")

    return _zone_clues(
        "logging",
        logging_zones(labels, created_at),
        duration,
        "logging",
    )


def _soil_clues(visual: dict, duration: float) -> list[dict]:
    """6.2 Грунт обочины: почвенная band-зона (поддержка метрикой sand)."""

    from app.services.visualAnalysisService.weakClues.soil import soil_zones

    labels = _geo_labels(visual, "soil")

    if not labels:
        return []

    # Средняя метрика sand по кадрам.
    frames = visual.get("frames") or []
    sand_values = [
        float((frame.get("metrics") or {}).get("sand") or 0.0)
        for frame in frames
        if isinstance(frame, dict)
    ]
    avg_sand = (sum(sand_values) / len(sand_values)) if sand_values else 0.0

    return _zone_clues(
        "soil",
        soil_zones(labels, metrics={"sand": avg_sand}),
        duration,
        "soil",
    )


def _farm_clues(visual: dict, duration: float) -> list[dict]:
    """6.5 Сельхозархитектура: марка «город/село» + band."""

    from app.services.visualAnalysisService.weakClues.farm import farm_zones

    labels = _geo_labels(visual, "farm")

    return _zone_clues("farm", farm_zones(labels), duration, "farm")


def _estate_clues(
    stages: dict,
    visual: dict,
    created_at,
    duration: float,
) -> list[dict]:
    """6.6–6.7 Усадьбы: типология + каталог + парк → point/polygon."""

    from app.services.visualAnalysisService.weakClues.estates import estate_zone

    labels = _geo_labels(visual, "estate")
    park_labels = _geo_labels(visual, "park")

    if not labels:
        return []

    zone = estate_zone(
        labels=labels,
        park_labels=park_labels,
        center=_localization_center(stages),
        created_at=created_at,
    )

    return _zone_clues("estate", [zone] if zone else [], duration, "estate")


def _pheno_reference_window(visual: dict) -> list[str] | None:
    """Окно даты, уже определённое фенологией сцены.

    Фено-марки кадров не должны противоречить сезону всей сцены:
    «распускающаяся берёза» в летнем ролике — ложная марка.
    """

    phenology = visual.get("phenology") or {}
    clue = phenology.get("clue") if isinstance(phenology, dict) else None
    details = (clue or {}).get("details") or {}
    window = details.get("date_window")

    if isinstance(window, (list, tuple)) and len(window) >= 2:
        start, end = window[0], window[1]

        if start and end:
            return [str(start)[:10], str(end)[:10]]

    return None


def _windows_overlap(left, right) -> bool:
    """Пересекаются ли два ISO-окна (включительно)."""

    if not left or not right or len(left) < 2 or len(right) < 2:
        return True

    left_start, left_end = str(left[0])[:10], str(left[1])[:10]
    right_start, right_end = str(right[0])[:10], str(right[1])[:10]

    return left_start <= right_end and right_start <= left_end


def _pheno_frame_clues(visual: dict, created_at, duration: float) -> list[dict]:
    """6.8 Фено-точность: марки по кадрам → окна дат; монтаж → конфликт."""

    from app.services.visualAnalysisService.weakClues.pheno_frame import pheno_frame_zones

    # Только сценовые кадры: макро (монеты, стена, снег на крупном
    # плане) не задают сезон всего ролика.
    frames = [
        frame
        for frame in (visual.get("frames") or [])
        if not (
            isinstance(frame.get("scene"), dict)
            and frame["scene"].get("kind") not in (None, "", "scene")
        )
    ]

    if not frames:
        return []

    zones = pheno_frame_zones(frames, created_at)

    # Сверяем марки с уже определённым окном фенологии: если марка
    # говорит «апрель–май», а сцена — лето, марка отбрасывается.
    reference = _pheno_reference_window(visual)

    if reference:
        zones = [
            zone for zone in zones
            if _windows_overlap(zone.get("time_window"), reference)
        ]

    clues = []

    for zone in zones:
        clues.append({
            "kind": "pheno_frame",
            "label": zone["label"],
            "text": (zone.get("implies") or {}).get("notes") or zone["label"],
            "confidence": zone["confidence"],
            "country_hints": {},
            "start": 0.0,
            "end": float(duration),
            "artifact": None,
            "frame_artifact": None,
            "details": {
                "origin": "pheno_frame",
                "zone": zone,
                "date_window": zone.get("time_window"),
            },
        })

    return clues


def _forest_clues(visual: dict, duration: float) -> list[dict]:
    """6.9 Тип леса: метки + метрики состава → band-зоны."""

    from app.services.visualAnalysisService.weakClues.forest import forest_type_zones

    labels = _geo_labels(visual, "forest")

    # Метрики: средние conifer/birch_bark/broadleaf/sand по кадрам.
    frames = visual.get("frames") or []
    keys = ("conifer", "birch_bark", "broadleaf", "sand")
    metrics: dict[str, float] = {}

    for key in keys:
        values = [
            float((frame.get("metrics") or {}).get(key) or 0.0)
            for frame in frames
            if isinstance(frame, dict)
        ]

        if values:
            metrics[key] = sum(values) / len(values)

    if not labels and not any(v > 0 for v in metrics.values()):
        return []

    return _zone_clues(
        "forest",
        forest_type_zones(labels, metrics),
        duration,
        "forest",
    )


def aggregate(
    evidence: list[dict],
    duration: float = 0.0,
) -> dict:
    return aggregation.aggregate(evidence, duration)


def readiness(aggregation_result: dict) -> dict:
    """Критерий готовности: ≥3 канала и ≤5 дорожных кандидатов."""

    channels = int(
        aggregation_result.get("orthogonal_channels") or 0
    )
    candidates = int(
        aggregation_result.get("road_candidate_count") or 0
    )

    return {
        "orthogonal_channels": channels,
        "road_candidate_count": candidates,
        "ready": channels >= 3 and 0 < candidates <= 5,
    }


__all__ = [
    "aggregate",
    "collect_weak_clues",
    "readiness",
]
