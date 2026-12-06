"""Поля ввода карта-сервиса: автозаполнение из результатов стадий.

Стадия `map_localization` принимает фиксированный набор полей, каждое
из которых может быть заполнено автоматически (из речи, OCR, метаданных,
слабых улик) или отредактировано пользователем. Ручное значение всегда
приоритетнее автоматического: поле получает ``source="user"``.

Здесь нет сетевых запросов и нет выводов — только извлечение уже
посчитанного. Пустой результат не ошибка: движок умеет работать от
априорных полос.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from app.config import GPS_ACCURACY_KM, PLACE_PRECISION_RADIUS_KM
from app.services.mapLocalizationService.geo_utils import (
    bbox_of,
    latitude_band,
    number,
)


SCHEMA_VERSION = 1

# Ключевые слова, по которым упомянутое место похоже на
# административный регион, а не на деревню или улицу.
REGION_WORDS = re.compile(
    r"\b(?:област\w*|кра[йяю]|республик\w*|автономн\w*|"
    r"район\w*|округ\w*|губерни\w*|oblast|krai|republic|region)\b",
    re.IGNORECASE,
)

# Ландшафтные признаки профиля места → единые id для поля ввода.
LANDSCAPE_KEYS = {
    "вода": "water",
    "water": "water",
    "лес": "forest",
    "forest": "forest",
    "поле": "field",
    "field": "field",
    "луг": "field",
    "застройк": "urban",
    "urban": "urban",
    "город": "urban",
    "дорог": "road",
    "road": "road",
    "болото": "wetland",
    "wetland": "wetland",
}

# Описание полей для формы: label, тип подсказки и откуда берётся.
FIELD_META: dict[str, dict] = {
    "gps_points": {
        "label": "GPS из метаданных",
        "kind": "points",
        "editable": False,
        "hint": "Прямая улика уровня 1: точка съёмки из файла.",
    },
    "place_queries": {
        "label": "Топонимы и адреса",
        "kind": "places",
        "editable": True,
        "hint": (
            "Названия мест из речи и OCR. Проверенные по справочнику "
            "уже имеют координаты; новые строки будут геокодированы."
        ),
    },
    "region_query": {
        "label": "Регион / район",
        "kind": "text",
        "editable": True,
        "hint": "Ограничивает поиск административной границей.",
    },
    "road_posts": {
        "label": "Км-столбы и номера дорог",
        "kind": "posts",
        "editable": True,
        "hint": "Например «Р-132, 45 км»: даёт точку на дороге.",
    },
    "latitude_band": {
        "label": "Полоса широт",
        "kind": "range",
        "editable": True,
        "hint": "Сужается ареалами видов, фенологией и датой файла.",
    },
    "date_window": {
        "label": "Окно даты съёмки",
        "kind": "dates",
        "editable": True,
        "hint": "Дата файла и фенологическое окно.",
    },
    "country": {
        "label": "Страна",
        "kind": "select",
        "editable": True,
        "hint": "Голосование текстовых и визуальных каналов.",
    },
    "landscape": {
        "label": "Ландшафт",
        "kind": "tags",
        "editable": True,
        "hint": "Вода, лес, поле, застройка — приоритет кандидатов.",
    },
    "exclude_areas": {
        "label": "Исключить области",
        "kind": "areas",
        "editable": True,
        "hint": "bbox, где съёмка невозможна (проверено вручную).",
    },
    "center": {
        "label": "Центр поиска",
        "kind": "point",
        "editable": True,
        "hint": "Ручная опорная точка, если координат из видео нет.",
    },
    "max_radius_km": {
        "label": "Максимальный радиус, км",
        "kind": "number",
        "editable": True,
        "hint": "Обрезает итоговую область: меньше — точнее план проверки.",
    },
    "use_network": {
        "label": "Использовать Nominatim и OSM",
        "kind": "bool",
        "editable": True,
        "hint": (
            "Геокодирование топонимов и сопоставление км-столбов. "
            "Без сети область остаётся, но точки не появляются."
        ),
    },
}

# Отображение типа точности геокодера в радиус (км) — из config.py.
RADIUS_BY_PRECISION = PLACE_PRECISION_RADIUS_KM


def collect_inputs(
    stages: dict,
    storage=None,
    overrides: dict | None = None,
) -> dict:
    """Собрать поля ввода: автозаполнение + ручные правки.

    ``overrides`` — словарь ``{field_id: value}`` из формы. Поле,
    присутствующее в overrides, помечается source="user".
    """

    stages = stages if isinstance(stages, dict) else {}
    overrides = overrides if isinstance(overrides, dict) else {}

    evidence = load_evidence(stages, storage)
    dossier = _dossier(stages)
    visual = _result(stages, "visual_analysis")
    audio = _result(stages, "audio_structure")
    metadata = _result(stages, "metadata")

    values: dict = {}
    origins: dict[str, list[str]] = {}

    values["gps_points"] = _gps_points(metadata, evidence)
    origins["gps_points"] = ["metadata", "location_evidence"]

    values["place_queries"] = _place_queries(dossier, evidence)
    origins["place_queries"] = ["speech", "visual_analysis", "location_evidence"]

    values["region_query"] = _region_query(dossier, evidence)
    origins["region_query"] = ["speech", "visual_analysis", "location_evidence"]

    values["road_posts"] = _road_posts(visual, dossier, evidence)
    origins["road_posts"] = ["visual_analysis", "location_evidence"]

    bands = _latitude_bands(evidence, visual, audio, dossier)
    values["latitude_band"] = _merge_band(bands)
    origins["latitude_band"] = [
        "visual_analysis",
        "audio_structure",
        "location_evidence",
    ]

    values["date_window"] = _date_window(metadata, evidence, visual)
    origins["date_window"] = ["metadata", "visual_analysis", "location_evidence"]

    values["country"] = _country(dossier)
    origins["country"] = ["location_evidence"]

    values["landscape"] = _landscape(visual, dossier)
    origins["landscape"] = ["visual_analysis", "place_profile"]

    values["exclude_areas"] = []
    origins["exclude_areas"] = []

    values["center"] = None
    origins["center"] = []

    values["max_radius_km"] = None
    origins["max_radius_km"] = []

    values["use_network"] = True
    origins["use_network"] = []

    values["bands_detail"] = bands
    values["clusters"] = _clusters(dossier)
    values["hypotheses"] = _hypotheses(dossier)

    # P0 (TZ_ZONE_CHANNELS §2): пересечение зон из локационного досье.
    zone = dossier.get("zone") or {}
    values["zone"] = zone
    values["zone_geometry"] = zone.get("zone_geometry")
    values["zone_area_km2"] = zone.get("zone_area_km2")
    origins["zone"] = ["location_evidence"]

    # 4.4 (TZ_ZONE_CHANNELS): вода как геометрия места. Улика уже
    # посчитана визуальным каналом; здесь только перенос диапазона
    # ширины и признака параллельной тропинки. Без воды — пусто.
    hydro = _hydro_clue(evidence, visual, stages)
    values["hydro_clue"] = hydro
    values["river_width_m"] = (
        (hydro.get("details") or {}).get("river_width_m")
        if hydro
        else None
    )
    values["river_parallel_path"] = bool(
        (hydro.get("details") or {}).get("parallel_path")
    ) if hydro else False
    origins["hydro_clue"] = ["visual_analysis", "location_evidence"]

    # Раздел 6 (TZ 6.3/6.4/6.10): сигналы для сетевых фильтров кандидатов.
    # Значения из уже посчитанных улик (без сети и без новых выводов
    # сверх чистого infer_road_class); движок применит фильтры только
    # при use_network. В FIELD_META их нет: это не поля формы.
    values.update(_section6_signals(evidence, visual))

    notes = _degradation_notes(stages, evidence)

    # Ручные правки перекрывают автозаполнение.
    sources: dict[str, str] = {}

    for field_id in FIELD_META:
        if field_id in overrides:
            values[field_id] = _normalize_field(field_id, overrides[field_id])
            sources[field_id] = "user"
        else:
            sources[field_id] = (
                "auto"
                if _has_value(values.get(field_id))
                else "empty"
            )

    return {
        "schema_version": SCHEMA_VERSION,
        "values": values,
        "sources": sources,
        "origins": origins,
        "fields": _field_payload(values, sources, origins),
        "notes": notes,
    }


def _hydro_clue(
    evidence: list,
    visual: dict,
    stages: dict,
) -> dict | None:
    """Улика «река + ширина + параллельная тропинка».

    Сначала берём готовую улику из location_evidence, иначе собираем
    её из визуального результата тем же модулем, что и слабые улики.
    """

    for item in evidence or []:
        if not isinstance(item, dict):
            continue

        details = item.get("details") or {}

        if item.get("kind") == "water" and details.get("origin") == "hydro":
            return item

    try:
        from app.services.visualAnalysisService.weakClues.hydro import (
            build_hydro_clue,
        )
    except ImportError:
        return None

    duration = float(
        (
            ((stages or {}).get("prepare") or {}).get("result") or {}
        ).get("duration")
        or 0.0
    )

    return build_hydro_clue(visual or {}, duration)


def _section6_signals(evidence: list, visual: dict) -> dict:
    """Сигналы для сетевых фильтров кандидатов (TZ 6.3/6.4/6.10).

    Только извлечение уже посчитанного: road_noise → класс дороги,
    метка «bridge» → виден ли мост, улика солнца → азимут тени.
    ``infer_road_class`` чистый и сетевого запроса не делает.
    """

    from app.services.geoInspectorService import roads

    evidence = evidence if isinstance(evidence, list) else []
    visual = visual if isinstance(visual, dict) else {}

    labels: list[str] = []
    bridge_visible = False

    for item in visual.get("unique_geo_clues") or []:
        if not isinstance(item, dict):
            continue

        label = str(item.get("label") or "")

        if label:
            labels.append(label)

        if str(item.get("type") or "") == "bridge":
            bridge_visible = True

    noise_class = None
    shadow = None

    for ev in evidence:
        if not isinstance(ev, dict):
            continue

        kind = ev.get("kind")
        details = ev.get("details") or {}

        if kind == "road_noise" and noise_class is None:
            noise_class = details.get("road_class")
        elif kind == "sun" and shadow is None:
            shadow = details.get("shadow_azimuth_deg")

    frames = visual.get("frames") or []
    sand_values = [
        float((frame.get("metrics") or {}).get("sand") or 0.0)
        for frame in frames
        if isinstance(frame, dict)
    ]
    avg_sand = (sum(sand_values) / len(sand_values)) if sand_values else 0.0

    features = roads.features_from_signals(
        labels,
        noise_class=noise_class,
        metrics={"sand": avg_sand},
    )

    return {
        "road_class_inferred": roads.infer_road_class(features) if features else None,
        "bridge_visible": bridge_visible,
        "shadow_azimuth_deg": shadow,
    }


# ─────────────────────── чтение источников ───────────────────────


def load_evidence(stages: dict, storage=None) -> list[dict]:
    """Улики из артефакта location_evidence (с контрактом implies).

    Стадия location_evidence кладёт полный список улик в файл, а в
    result оставляет досье. Если файл недоступен — работаем по досье:
    это деградация, а не падение.
    """

    result = _result(stages, "location_evidence")
    artifact = result.get("artifact")

    if not isinstance(artifact, str) or not artifact:
        return []

    path = None

    try:
        if storage is not None:
            path = storage.resolve(artifact)
        elif not Path(artifact).is_absolute():
            path = None
        else:
            path = Path(artifact)
    except (OSError, ValueError):
        path = None

    if path is None:
        return []

    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []

    items = payload.get("evidence") if isinstance(payload, dict) else None

    return [
        item for item in (items or []) if isinstance(item, dict)
    ]


def _result(stages: dict, name: str) -> dict:
    stage = stages.get(name) if isinstance(stages, dict) else None

    if not isinstance(stage, dict):
        return {}

    if stage.get("status") not in ("completed", "partial"):
        return {}

    result = stage.get("result")

    return result if isinstance(result, dict) else {}


def _dossier(stages: dict) -> dict:
    result = _result(stages, "location_evidence")
    dossier = result.get("dossier")

    return dossier if isinstance(dossier, dict) else {}


# ─────────────────────── извлечение полей ───────────────────────


def _gps_points(metadata: dict, evidence: list[dict]) -> list[dict]:
    points = []

    for item in metadata.get("gps") or []:
        latitude = number(
            item.get("latitude") if isinstance(item, dict) else None
        )
        longitude = number(
            item.get("longitude") if isinstance(item, dict) else None
        )

        if latitude is None or longitude is None:
            continue

        points.append({
            "lat": latitude,
            "lon": longitude,
            "radius_km": GPS_ACCURACY_KM,
            "confidence": 0.95,
            "origin": "metadata",
            "label": "GPS метаданных файла",
        })

    for item in evidence:
        if item.get("type") != "coordinates" and item.get("kind") != "coordinates":
            continue

        implies = item.get("implies") or {}
        details = item.get("details") or {}
        latitude = number(details.get("latitude") or implies.get("lat"))
        longitude = number(details.get("longitude") or implies.get("lon"))

        if latitude is None or longitude is None:
            continue

        entry = {
            "lat": latitude,
            "lon": longitude,
            "radius_km": GPS_ACCURACY_KM,
            "confidence": number(item.get("weight") or item.get("confidence"), 0.6),
            "origin": details.get("origin") or "text",
            "label": str(item.get("label") or "Координаты в тексте"),
        }

        if not any(
            point["lat"] == entry["lat"] and point["lon"] == entry["lon"]
            for point in points
        ):
            points.append(entry)

    return points[:10]


def _place_queries(dossier: dict, evidence: list[dict]) -> list[dict]:
    """Топонимы и адреса: проверенные несут координаты и точность."""

    places: dict[str, dict] = {}

    for item in evidence:
        kind = item.get("kind") or item.get("type")

        if kind not in ("place_mention", "address", "place_name"):
            continue

        details = item.get("details") or {}
        text = " ".join(
            str(
                details.get("place")
                or item.get("observed")
                or item.get("text")
                or ""
            ).split()
        )

        if len(text) < 4:
            continue

        validation = details.get("validation")
        latitude = number(details.get("latitude"))
        longitude = number(details.get("longitude"))
        precision = str(details.get("precision") or "")

        entry = places.setdefault(
            text.casefold(),
            {
                "text": text[:160],
                "kind": kind,
                "lat": None,
                "lon": None,
                "precision": "",
                "display_name": "",
                "validation": validation or "unverified",
                "confidence": 0.0,
                "cluster_id": item.get("cluster_id"),
                "timestamp": number(item.get("start")),
            },
        )
        entry["confidence"] = max(
            entry["confidence"],
            number(item.get("confidence") or item.get("weight"), 0.3),
        )

        if validation == "confirmed" and latitude is not None and longitude is not None:
            entry["lat"] = latitude
            entry["lon"] = longitude
            entry["precision"] = precision
            entry["display_name"] = str(details.get("display_name") or "")[:240]
            entry["validation"] = "confirmed"

    for item in dossier.get("place_candidates") or []:
        text = " ".join(str(item.get("text") or "").split())

        if len(text) < 4:
            continue

        entry = places.setdefault(
            text.casefold(),
            {
                "text": text[:160],
                "kind": "place_mention",
                "lat": None,
                "lon": None,
                "precision": "",
                "display_name": "",
                "validation": "unverified",
                "confidence": 0.0,
                "cluster_id": None,
                "timestamp": None,
            },
        )
        entry["confidence"] = max(
            entry["confidence"],
            number(item.get("confidence"), 0.3),
        )

    result = sorted(
        places.values(),
        key=lambda item: (
            item["lat"] is None,
            -item["confidence"],
        ),
    )

    return result[:12]


def _region_query(dossier: dict, evidence: list[dict]) -> dict | None:
    """Упомянутый административный регион (текст + координаты, если есть)."""

    best = None

    for item in evidence:
        details = item.get("details") or {}
        text = " ".join(
            str(details.get("place") or item.get("text") or "").split()
        )

        if not text or not REGION_WORDS.search(text):
            continue

        confidence = number(item.get("confidence") or item.get("weight"), 0.3)
        latitude = number(details.get("latitude"))
        longitude = number(details.get("longitude"))

        if best is None or confidence > best["confidence"]:
            best = {
                "text": text[:160],
                "lat": latitude,
                "lon": longitude,
                "precision": str(details.get("precision") or ""),
                "confidence": confidence,
            }

    if best is None:
        for item in dossier.get("place_candidates") or []:
            text = " ".join(str(item.get("text") or "").split())

            if text and REGION_WORDS.search(text):
                best = {
                    "text": text[:160],
                    "lat": None,
                    "lon": None,
                    "precision": "",
                    "confidence": number(item.get("confidence"), 0.3),
                }
                break

    return best


def _road_posts(
    visual: dict,
    dossier: dict,
    evidence: list[dict] | None = None,
) -> list[dict]:
    """Км-столбы из OCR, дорожных улик и кандидатов досье."""

    posts: dict[tuple, dict] = {}

    # Живые улики km_post/km_post_match — первичный источник. Поле
    # не должно пустовать, если улика уже есть в досье.
    for item in evidence or []:
        type_name = item.get("type") or item.get("kind")

        if type_name not in ("km_post", "km_post_match"):
            continue

        details = item.get("details") or {}
        implies = item.get("implies") or {}
        road_ref = (
            implies.get("road_ref")
            or details.get("road_ref")
        )
        km = number(
            implies.get("km")
            if implies.get("km") is not None
            else details.get("km"),
            None,
        )

        if not road_ref and km is None:
            continue

        key = (str(road_ref or "").casefold(), km)
        posts[key] = {
            "road_ref": road_ref,
            "km": km,
            "raw": str(
                details.get("raw_text")
                or item.get("observed")
                or item.get("text")
                or ""
            )[:120],
            "confidence": number(
                item.get("weight") or item.get("confidence"),
                0.6,
            ),
            "timestamp": number(item.get("start")),
            "artifact": item.get("artifact"),
            "matched": type_name == "km_post_match",
            "lat": number(
                details.get("latitude")
                or (details.get("osm_match") or {}).get("latitude"),
                None,
            ),
            "lon": number(
                details.get("longitude")
                or (details.get("osm_match") or {}).get("longitude"),
                None,
            ),
            "origin": "evidence",
        }

    for item in visual.get("km_post_clues") or []:
        details = item.get("details") or {}
        road_ref = details.get("road_ref")
        km = number(details.get("km"))

        if not road_ref and km is None:
            continue

        key = (str(road_ref or "").casefold(), km)
        posts[key] = {
            "road_ref": road_ref,
            "km": km,
            "raw": str(details.get("raw_text") or item.get("text") or "")[:120],
            "confidence": number(item.get("confidence"), 0.6),
            "timestamp": number(item.get("start")),
            "artifact": item.get("artifact"),
            "matched": bool((details.get("osm_match") or {}).get("matched")),
            "lat": number((details.get("osm_match") or {}).get("latitude")),
            "lon": number((details.get("osm_match") or {}).get("longitude")),
            "origin": "ocr",
        }

    for item in dossier.get("road_candidates") or []:
        road_ref = item.get("road_ref")

        if not road_ref:
            continue

        for km in item.get("km") or []:
            key = (str(road_ref).casefold(), number(km))

            if key in posts:
                continue

            posts[key] = {
                "road_ref": road_ref,
                "km": number(km),
                "raw": f"{road_ref}, {km} км",
                "confidence": number(item.get("confidence"), 0.4),
                "timestamp": None,
                "artifact": None,
                "matched": False,
                "lat": None,
                "lon": None,
                "origin": "road_candidates",
            }

    return sorted(
        posts.values(),
        key=lambda item: -item["confidence"],
    )[:8]


def _latitude_bands(
    evidence: list[dict],
    visual: dict,
    audio: dict,
    dossier: dict,
) -> list[dict]:
    """Широтные полосы из улик: птицы, деревья, фенология, гипотезы."""

    bands = []

    for item in evidence:
        implies = item.get("implies") or {}
        band = latitude_band(implies.get("region"))

        if not band:
            continue

        group = str(item.get("orthogonal_group") or "")

        if group in ("geo", "meta"):
            # Прямые координаты и метаданные — не априорная полоса.
            continue

        bands.append({
            "id": f"{group}-{len(bands) + 1}",
            "label": str(item.get("observed") or item.get("type") or "")[:120],
            "band": band,
            "weight": number(item.get("weight"), 0.3),
            "group": group,
            "source": item.get("type") or item.get("kind"),
        })

    for item in (dossier.get("hypotheses") or [])[:6]:
        band = latitude_band(item.get("region"))

        if not band:
            continue

        bands.append({
            "id": f"hypo-{len(bands) + 1}",
            "label": str(item.get("statement") or "")[:160],
            "band": band,
            "weight": number(item.get("confidence"), 0.2),
            "group": "hypothesis",
            "source": "hypotheses",
        })

    phenology = visual.get("phenology") or {}
    clue = phenology.get("clue") if isinstance(phenology, dict) else None
    details = (clue or {}).get("details") or {}
    band = latitude_band(details.get("latitude_band"))

    if band:
        bands.append({
            "id": "phenology-band",
            "label": "Фенологическая полоса",
            "band": band,
            "weight": number((clue or {}).get("confidence"), 0.4),
            "group": "season",
            "source": "phenology",
        })

    return bands[:20]


def _merge_band(bands: list[dict]) -> list[float] | None:
    """Пересечение полос; пустое пересечение → объединение сильнейших."""

    bands = [
        item for item in bands
        if latitude_band(item.get("band"))
    ]

    if not bands:
        return None

    ordered = sorted(bands, key=lambda item: -number(item.get("weight"), 0.0))
    current = latitude_band(ordered[0]["band"])

    for item in ordered[1:]:
        other = latitude_band(item["band"])
        low = max(current[0], other[0])
        high = min(current[1], other[1])

        if low <= high:
            current = [low, high]

    if current[1] - current[0] >= 0.2:
        return [round(current[0], 4), round(current[1], 4)]

    union = [
        min(item[0] for item in (latitude_band(b["band"]) for b in bands)),
        max(item[1] for item in (latitude_band(b["band"]) for b in bands)),
    ]

    return [round(union[0], 4), round(union[1], 4)]


def _date_window(
    metadata: dict,
    evidence: list[dict],
    visual: dict,
) -> list[str] | None:
    """Окно съёмки = сцена ∩ [−∞, дата файла].

    Не объединение несопоставимых источников: дата файла — только
    верхняя граница, сезон дают фенология и растительность. При
    конфликте сцена сильнее файла.
    """

    scene = []
    created_at = str(metadata.get("created_at") or "")[:10] or None

    for item in evidence:
        if item.get("type") not in ("phenology", "vegetation"):
            continue

        window = (item.get("implies") or {}).get("time")

        if not (isinstance(window, (list, tuple)) and len(window) >= 2):
            continue

        if window[0] and window[1]:
            scene.append({
                "window": [str(window[0])[:10], str(window[1])[:10]],
                "weight": number(item.get("weight"), 0.0),
            })

    phenology = (visual.get("phenology") or {}).get("clue") or {}
    window = (phenology.get("details") or {}).get("date_window")

    if isinstance(window, (list, tuple)) and len(window) >= 2:
        if window[0] and window[1]:
            scene.append({
                "window": [str(window[0])[:10], str(window[1])[:10]],
                "weight": number(
                    (phenology.get("details") or {}).get("confidence"),
                    0.4,
                ),
            })

    if scene:
        scene.sort(key=lambda item: -item["weight"])
        start, end = scene[0]["window"]

        if created_at and created_at < start:
            # Файл «раньше сцены» — дата файла недостоверна.
            return [start, end]

        if created_at and start <= created_at < end:
            return [start, created_at]

        return [start, end]

    if created_at:
        return [created_at, created_at]

    return None


def _country(dossier: dict) -> dict | None:
    candidates = dossier.get("country_candidates") or []

    if not candidates:
        return None

    top = candidates[0]

    if number(top.get("score"), 0.0) < 0.3:
        return None

    return {
        "code": str(top.get("code") or ""),
        "name": str(top.get("name") or top.get("code") or ""),
        "score": number(top.get("score"), 0.0),
        "signals": [str(item) for item in (top.get("signals") or [])][:4],
    }


def _landscape(visual: dict, dossier: dict) -> list[str]:
    profile = visual.get("profile") or {}
    items = profile.get("landscape") or []

    if not items:
        profile = (dossier.get("profile") or {}).get("visual") or {}
        items = profile.get("landscape") or []

    result = []

    for item in items:
        text = str(item).casefold()

        for needle, key in LANDSCAPE_KEYS.items():
            if needle in text and key not in result:
                result.append(key)

    return result[:8]


def _clusters(dossier: dict) -> list[dict]:
    """Кластеры-фрагменты ролика: окно времени и каналы улик."""

    aggregation = dossier.get("aggregation") or {}
    clusters = []

    for item in aggregation.get("clusters") or []:
        start = number(item.get("start"))
        end = number(item.get("end"))

        if start is None or end is None:
            continue

        clusters.append({
            "index": item.get("index"),
            "start": round(start, 3),
            "end": round(end, 3),
            "channels": item.get("channels") or [],
            "kinds": item.get("kinds") or [],
            "confidence": number(
                (item.get("score") or {}).get("combined_confidence"),
                0.0,
            ),
        })

    return clusters[:8]


def _hypotheses(dossier: dict) -> list[dict]:
    hypotheses = []

    for item in dossier.get("hypotheses") or []:
        hypotheses.append({
            "id": item.get("id"),
            "statement": str(item.get("statement") or "")[:200],
            "confidence": number(item.get("confidence"), 0.0),
            "region": latitude_band(item.get("region")),
            "cluster_id": item.get("cluster_id"),
            "next_check": str(item.get("next_check") or "")[:240],
        })

    return hypotheses[:6]


def _degradation_notes(stages: dict, evidence: list[dict]) -> list[str]:
    notes = []

    if not evidence:
        notes.append(
            "Улики location_evidence не прочитаны: поля заполняются "
            "по досье, список топонимов может быть короче."
        )

    for stage in ("location_evidence", "visual_analysis", "metadata"):
        state = (stages.get(stage) or {})

        if state.get("status") in ("failed", "skipped"):
            notes.append(
                f"Стадия «{stage}» недоступна ({state.get('status')}): "
                "часть полей ввода осталась пустой."
            )

    note = str(
        (_result(stages, "location_evidence").get("note")) or ""
    )

    if "Nominatim" in note:
        notes.append(
            "Часть топонимов не проверена справочником — их координаты "
            "не заполнены."
        )

    return notes


# ─────────────────────── форма (для UI) ───────────────────────


def _normalize_field(field_id: str, value):
    """Привести ручное значение поля к внутреннему формату."""

    if field_id == "place_queries":
        places = []

        for item in value if isinstance(value, list) else []:
            if isinstance(item, str):
                text = " ".join(item.split())

                if len(text) >= 4:
                    places.append({
                        "text": text[:160],
                        "kind": "place_mention",
                        "lat": None,
                        "lon": None,
                        "precision": "",
                        "display_name": "",
                        "validation": "unverified",
                        "confidence": 0.4,
                        "cluster_id": None,
                        "timestamp": None,
                    })
                continue

            if not isinstance(item, dict):
                continue

            text = " ".join(str(item.get("text") or "").split())

            if len(text) < 4:
                continue

            places.append({
                "text": text[:160],
                "kind": str(item.get("kind") or "place_mention"),
                "lat": number(item.get("lat")),
                "lon": number(item.get("lon")),
                "precision": str(item.get("precision") or ""),
                "display_name": str(item.get("display_name") or "")[:240],
                "validation": str(item.get("validation") or "unverified"),
                "confidence": number(item.get("confidence"), 0.4),
                "cluster_id": item.get("cluster_id"),
                "timestamp": number(item.get("timestamp")),
            })

        return places[:12]

    if field_id == "road_posts":
        posts = []

        for item in value if isinstance(value, list) else []:
            if isinstance(item, str):
                road_ref, km = _parse_post_text(item)

                if road_ref or km is not None:
                    posts.append({
                        "road_ref": road_ref,
                        "km": km,
                        "raw": item[:120],
                        "confidence": 0.5,
                        "timestamp": None,
                        "artifact": None,
                        "matched": False,
                        "lat": None,
                        "lon": None,
                        "origin": "user",
                    })
                continue

            if not isinstance(item, dict):
                continue

            road_ref = item.get("road_ref")
            km = number(item.get("km"))

            if not road_ref and km is None:
                continue

            posts.append({
                "road_ref": str(road_ref) if road_ref else None,
                "km": km,
                "raw": str(item.get("raw") or "")[:120],
                "confidence": number(item.get("confidence"), 0.5),
                "timestamp": number(item.get("timestamp")),
                "artifact": item.get("artifact"),
                "matched": bool(item.get("matched")),
                "lat": number(item.get("lat")),
                "lon": number(item.get("lon")),
                "origin": "user",
            })

        return posts[:8]

    if field_id == "region_query":
        if isinstance(value, dict):
            text = " ".join(str(value.get("text") or "").split())

            if not text:
                return None

            return {
                "text": text[:160],
                "lat": number(value.get("lat")),
                "lon": number(value.get("lon")),
                "precision": str(value.get("precision") or ""),
                "confidence": number(value.get("confidence"), 0.5),
            }

        text = " ".join(str(value or "").split())

        return {
            "text": text[:160],
            "lat": None,
            "lon": None,
            "precision": "",
            "confidence": 0.5,
        } if text else None

    if field_id == "latitude_band":
        return latitude_band(value)

    if field_id == "date_window":
        if isinstance(value, (list, tuple)) and len(value) >= 2:
            start = str(value[0] or "")[:10]
            end = str(value[1] or "")[:10]

            if start and end:
                return [min(start, end), max(start, end)]

        return None

    if field_id == "country":
        if isinstance(value, dict):
            return {
                "code": str(value.get("code") or ""),
                "name": str(value.get("name") or ""),
                "score": number(value.get("score"), 0.5),
                "signals": [],
            } or None

        code = str(value or "").strip().upper()

        return {
            "code": code,
            "name": code,
            "score": 0.8,
            "signals": ["выбрано вручную"],
        } if code else None

    if field_id == "exclude_areas":
        areas = []

        for item in value if isinstance(value, list) else []:
            bbox = bbox_of(item)

            if bbox:
                areas.append(bbox)

        return areas[:6]

    if field_id == "center":
        if isinstance(value, dict):
            latitude = number(value.get("lat"))
            longitude = number(value.get("lon"))
        elif isinstance(value, (list, tuple)) and len(value) >= 2:
            latitude, longitude = number(value[0]), number(value[1])
        else:
            latitude = longitude = None

        if latitude is None or longitude is None:
            return None

        return {
            "lat": latitude,
            "lon": longitude,
            "radius_km": number(
                value.get("radius_km") if isinstance(value, dict) else None,
                5.0,
            ) or 5.0,
        }

    if field_id == "max_radius_km":
        value = number(value)

        return max(0.5, value) if value else None

    if field_id == "use_network":
        return bool(value)

    if field_id == "landscape":
        tags = []

        for item in value if isinstance(value, list) else []:
            tag = str(item).strip().casefold()

            if tag and tag not in tags:
                tags.append(tag[:32])

        return tags[:8]

    if field_id == "gps_points":
        return value if isinstance(value, list) else []

    return value


_POST_RE = re.compile(
    r"([12]?\s?[АМР]\s?-?\s?\d{1,3})",
    re.IGNORECASE,
)

_POST_KM_RE = re.compile(
    r"(\d{1,3}(?:[.,]\d{1,3})?)\s*(?:км|km)?",
    re.IGNORECASE,
)


def _parse_post_text(text: str) -> tuple[str | None, float | None]:
    """Разобрать ручную строку вида «Р-132 45 км»."""

    raw = " ".join(str(text or "").split())

    if not raw:
        return None, None

    road_ref = None
    match = _POST_RE.search(raw)

    if match:
        road_ref = re.sub(r"\s+", "", match.group(1)).upper()
        road_ref = re.sub(r"([АМР])(\d)", r"\1-\2", road_ref)

    remainder = raw[match.end():] if match else raw
    km = None
    km_match = _POST_KM_RE.search(remainder)

    if km_match:
        km = number(km_match.group(1).replace(",", "."))

    return road_ref, km


def _has_value(value) -> bool:
    if value in (None, "", True, False):
        return value is True

    if isinstance(value, (list, tuple, dict)):
        return bool(value)

    return True


def _display_value(field_id: str, value):
    """Человекочитаемое значение для формы без `[object Object]`."""

    if field_id == "region_query" and isinstance(value, dict):
        return str(value.get("text") or value.get("name") or "")

    if field_id == "country" and isinstance(value, dict):
        return str(value.get("name") or value.get("code") or "")

    if field_id == "date_window" and isinstance(value, (list, tuple)):
        return "…".join(str(item) for item in value[:2])

    if field_id == "latitude_band" and isinstance(value, (list, tuple)):
        return "–".join(str(item) for item in value[:2])

    if field_id == "road_posts" and isinstance(value, (list, tuple)):
        return "; ".join(
            str(item.get("raw") or "")
            or ", ".join(
                part for part in (
                    str(item.get("road_ref") or ""),
                    (
                        f"{item['km']:g} км"
                        if item.get("km") is not None
                        else ""
                    ),
                )
                if part
            )
            for item in value
            if isinstance(item, dict)
        )

    if isinstance(value, (dict, list, tuple)):
        return ""

    return "" if value is None else str(value)


def _field_payload(
    values: dict,
    sources: dict,
    origins: dict,
) -> list[dict]:
    fields = []

    for field_id, meta in FIELD_META.items():
        value = values.get(field_id)
        source = sources.get(field_id, "empty")

        fields.append({
            "id": field_id,
            "label": meta["label"],
            "kind": meta["kind"],
            "editable": meta["editable"],
            "hint": meta["hint"],
            "source": source,
            "origin_stages": origins.get(field_id) or [],
            "filled": _has_value(value),
            "value": value,
            "display": _display_value(field_id, value),
            "count": (
                len(value)
                if isinstance(value, (list, tuple))
                else None
            ),
        })

    return fields


__all__ = [
    "FIELD_META",
    "RADIUS_BY_PRECISION",
    "SCHEMA_VERSION",
    "collect_inputs",
    "load_evidence",
]
