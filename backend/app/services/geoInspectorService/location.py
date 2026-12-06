"""Локационное досье.

Собирает признаки из всех этапов: адреса, топонимы, телефоны,
домены, бренды, номера, валюту, язык, GPS, аудио и объекты сцены.
geo.py оценивает и объединяет их, после чего этап сохраняет
кандидатов по странам и местам и готовые поисковые запросы.

Файловые операции идут через StorageService: досье пишется в
runs/<run_id>/location_evidence.json, а в result["artifact"]
сохраняется путь относительно folder (storage.relative).
"""

import json
from collections import Counter

from app.config import ASR_UNCERTAIN_FACTOR, UNVERIFIED_CLUE_FACTOR
from app.storage import StorageService
from app.services.visualAnalysisService import text_sources
from app.services.geoInspectorService.geo import (
    device_evidence,
    extract_text_evidence,
    summarize,
)
from app.services.geoInspectorService.place_validation import NominatimValidator
from app.services.geoInspectorService.geo_claims import claim_evidence
from app.core.engine.conclusions.evidence.contract import enrich_evidence
from app.services.visualAnalysisService.weakClues import collect_weak_clues
from app.utils.observations import observation


MAX_OBSERVATIONS = 300


def extract_location_evidence(
    storage: StorageService,
    stages: dict,
    progress,
) -> dict:
    prepared = stages.get("prepare", {}).get(
        "result",
        {},
    )
    duration = float(prepared.get("duration", 0.0))

    progress(0, "Собираю текстовые географические признаки")

    evidence = []
    origins = _text_origins(stages)
    validator = NominatimValidator()

    for index, (item, source_name) in enumerate(origins):
        if index % 20 == 0:
            progress(
                min(35, index / max(1, len(origins)) * 35),
                "Разбираю текст и метаданные: "
                f"{index + 1}/{len(origins)}",
            )

        for found in extract_text_evidence(
            item.get("text", ""),
            source_name,
        ):
            found["start"] = float(item.get("start", 0.0))
            found["end"] = float(item.get("end", 0.0))
            found["artifact"] = item.get("artifact")
            found["frame_artifact"] = item.get(
                "frame_artifact"
            )
            found["origin_observation_id"] = item.get("id")
            _validate_place(found, item, validator)
            evidence.append(found)

    progress(40, "Добавляю GPS и сведения об устройстве")

    evidence.extend(
        _metadata_coordinates(stages, duration)
    )
    evidence.extend(
        _metadata_context(stages, duration)
    )

    progress(55, "Добавляю визуальный и звуковой профиль")

    evidence.extend(_visual_evidence(stages, duration))
    evidence.extend(_road_evidence(stages, duration))
    audio_evidence, rejected_sounds = _audio_evidence(stages, duration)
    evidence.extend(audio_evidence)
    evidence.extend(_scene_evidence(stages, duration))
    evidence.extend(_structure_evidence(stages, duration))
    evidence.extend(_landmark_evidence(stages, duration))

    progress(65, "Добавляю слабые улики: фенология, птицы, столбы")

    evidence.extend(collect_weak_clues(stages, duration))
    evidence.extend(claim_evidence(stages, duration))

    evidence = _merge(evidence)
    evidence = _limit(evidence)

    profile = _profile(stages)
    evidence = enrich_evidence(evidence, duration, profile)

    progress(75, "Формирую локационное досье")

    dossier = summarize(
        evidence,
        profile,
        duration,
        resolve_network=True,
        stages=stages,
    )
    dossier["rejected_sounds"] = rejected_sounds

    if rejected_sounds:
        rejected_lines = []

        for item in rejected_sounds:
            label = item.get("label_ru") or "звук"
            seconds = item.get("total_seconds")
            confidence = item.get("max_confidence")
            measured = []

            if seconds is not None:
                measured.append(f"{seconds:g} с")

            if confidence is not None:
                measured.append(f"{round(float(confidence) * 100)}%")

            suffix = f" ({', '.join(measured)})" if measured else ""
            rejected_lines.append(
                f"Отбраковано звуком: „{label}“{suffix} — "
                f"{item.get('reason') or 'ниже порога'}"
            )

        dossier["summary"] = (
            str(dossier.get("summary") or "")
            + "\n"
            + "\n".join(rejected_lines)
        )

    observations = _build_observations(
        evidence,
        duration,
    )

    dossier_path = storage.run_path("location_evidence.json")
    dossier_path.write_text(
        json.dumps(
            {
                "dossier": dossier,
                "evidence": evidence,
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )

    progress(100, "Локационное досье готово")

    hypotheses = dossier.get("hypotheses") or []

    if hypotheses:
        lead = hypotheses[0]
        note = (
            f"Ведущая гипотеза: {lead.get('statement')}. "
            f"Проверка: {lead.get('next_check')}"
        )
    else:
        note = "Гипотезы сформированы по доступным уликам."

    km_note = _km_match_note(stages)

    if km_note:
        note = f"{note} {km_note}"

    validation_note = validator.note()

    if validation_note:
        note = f"{note} {validation_note}"

    return {
        "dossier": dossier,
        "artifact": storage.relative(dossier_path),
        "observations": observations,
        "rejected_sounds": rejected_sounds,
        "note": note,
    }


def _validate_place(found: dict, item: dict, validator: NominatimValidator) -> None:
    """Сверить топоним/адрес со справочником до заведения улики.

    Подтверждённое место получает точность и координаты. Неизвестное
    перестаёт быть топонимом (тип ``text``), чтобы не порождать
    гипотезу R2. При недоступности Nominatim улика сохраняется, но с
    пониженным весом и пометкой «не проверено».
    """

    if found.get("kind") not in ("place_mention", "address"):
        return

    details = found.setdefault("details", {})
    query = str(
        details.get("place")
        or found.get("text")
        or ""
    ).strip()
    result = validator.validate(query)
    status = result.get("status")
    uncertain = bool(item.get("uncertain")) or _uncertain_segments(item)
    factor = ASR_UNCERTAIN_FACTOR if uncertain else 1.0
    base = float(found.get("confidence", 0.0))

    if status == "confirmed":
        details["validation"] = "confirmed"
        details["precision"] = result.get("precision")
        details["latitude"] = result.get("lat")
        details["longitude"] = result.get("lon")
        details["display_name"] = result.get("display_name")
        found["confidence"] = round(
            min(0.95, base * factor + 0.2),
            3,
        )
        return

    if status == "unknown":
        details["validation"] = "unknown"
        details["rejected"] = True
        details["rejected_text"] = query
        details["validation_note"] = (
            "топоним не найден в справочнике, гипотеза R2 не строится"
        )
        found["kind"] = "text"
        found["label"] = "Непроверенное упоминание места"
        found["confidence"] = round(base * factor * 0.5, 3)
        return

    _mark_unvalidated(found, item)
    details["validation_note"] = (
        "Nominatim недоступен, место не проверено: "
        + str(result.get("reason") or "нет ответа")
    )


def _mark_unvalidated(found: dict, item: dict) -> None:
    """Понизить вес топонима/адреса, который ещё ничем не подтверждён.

    Речь с низкой уверенностью и любой текст до сверки со справочником
    (P0-4 Nominatim) не может весить как проверенная улика. Улику не
    выбрасываем: снижаем confidence и ставим явную пометку.
    """

    if found.get("kind") not in ("place_mention", "address"):
        return

    uncertain = bool(item.get("uncertain")) or _uncertain_segments(item)
    factor = UNVERIFIED_CLUE_FACTOR

    if uncertain:
        factor *= ASR_UNCERTAIN_FACTOR

    found["confidence"] = round(
        float(found.get("confidence", 0.0)) * factor,
        3,
    )

    details = found.setdefault("details", {})
    details["validation"] = "unverified"
    details["validation_note"] = (
        "распознавание неуверенное, место не проверено по справочнику"
        if uncertain
        else "место не проверено по справочнику"
    )


def _uncertain_segments(item: dict) -> bool:
    data = item.get("data") or {}
    segments = data.get("segments")

    if not isinstance(segments, list):
        return False

    return any(
        isinstance(segment, dict) and segment.get("uncertain")
        for segment in segments
    )


def _text_origins(stages: dict) -> list[tuple[dict, str]]:
    origins = []

    for item in text_sources.text_observations(stages):
        if item.get("review") == "rejected":
            continue

        text = item.get("corrected_text")

        if text is None:
            text = item.get("text", "")

        text = str(text).strip()

        if text:
            entry = dict(item)
            entry["text"] = text
            origins.append((entry, "ocr"))

    for stage_name in (
        "metadata",
        "speech",
    ):
        for item in _completed_observations(
            stages,
            stage_name,
        ):
            text = item.get("corrected_text")

            if text is None:
                text = item.get("text", "")

            text = str(text).strip()

            if text:
                entry = dict(item)
                entry["text"] = text
                origins.append((entry, stage_name))

    return origins


def _completed_observations(
    stages: dict,
    stage_name: str,
) -> list[dict]:
    stage = stages.get(stage_name, {})

    if stage.get("status") != "completed":
        return []

    return [
        item
        for item in stage.get("observations", [])
        if item.get("review") != "rejected"
    ]


def _km_match_note(stages: dict) -> str:
    """Честная пометка: км-столб есть, а OSM-точки для сверки нет."""

    visual = stages.get("visual_analysis", {}).get("result") or {}
    clues = visual.get("km_post_clues") or []

    if not clues:
        return ""

    for clue in clues:
        details = clue.get("details") or {}
        match = details.get("osm_match") or {}

        if match.get("matched"):
            return ""

    return (
        "Км-столб распознан, но сопоставление с OSM не выполнено: "
        "нет данных о точках километровых столбов."
    )


def _metadata_coordinates(
    stages: dict,
    duration: float,
) -> list[dict]:
    result = stages.get("metadata", {}).get(
        "result",
        {},
    )

    evidence = []

    for item in result.get("gps", []):
        try:
            latitude = float(item["latitude"])
            longitude = float(item["longitude"])

        except (KeyError, TypeError, ValueError):
            continue

        evidence.append({
            "kind": "coordinates",
            "label": "GPS-координаты файла",
            "text": f"{latitude:.6f}, {longitude:.6f}",
            "confidence": 0.95,
            "country_hints": {},
            "start": 0.0,
            "end": duration,
            "artifact": None,
            "frame_artifact": None,
            "origin_observation_id": None,
            "details": {
                "latitude": latitude,
                "longitude": longitude,
                "origin": "metadata",
            },
        })

    return evidence


def _metadata_context(
    stages: dict,
    duration: float,
) -> list[dict]:
    result = stages.get("metadata", {}).get(
        "result",
        {},
    )
    evidence = []

    for item in device_evidence(result.get("device")):
        item.update({
            "start": 0.0,
            "end": duration,
            "artifact": None,
            "frame_artifact": None,
        })
        evidence.append(item)

    created_at = result.get("created_at")

    if created_at:
        # Дата файла — только служебная метка. Она не подтверждает
        # сезон или место: видео может быть нарезкой из разных съёмок.
        evidence.append({
            "kind": "created_at",
            "label": "Дата создания файла (не подтверждение места)",
            "text": (
                f"Дата создания файла: {created_at}; "
                "это метаданные, а не подтверждение сезона или места"
            ),
            "confidence": 0.2,
            "country_hints": {},
            "start": 0.0,
            "end": duration,
            "artifact": None,
            "frame_artifact": None,
            "details": {
                "created_at": created_at,
                "season": None,
            },
        })

    return evidence


def _visual_evidence(
    stages: dict,
    duration: float,
) -> list[dict]:
    result = stages.get("visual_analysis", {}).get(
        "result",
        {},
    )
    if not result:
        result = stages.get("visual_profile", {}).get(
            "result",
            {},
        )
    profile = result.get("profile") or {}

    if not profile:
        return []

    landscape = ", ".join(
        profile.get("landscape", [])
    ) or "признаки не выражены"

    text = (
        f"Визуальный профиль: "
        f"{profile.get('lighting')}; "
        f"{profile.get('weather')}; "
        f"{profile.get('season')}; "
        f"ландшафт: {landscape}"
    )

    return [{
        "kind": "visual_profile",
        "label": "Визуальный профиль места",
        "text": text,
        "confidence": 0.35,
        "country_hints": {},
        "start": 0.0,
        "end": duration,
        "artifact": None,
        "frame_artifact": None,
        "details": {
            "profile": profile,
        },
    }]


def _road_evidence(
    stages: dict,
    duration: float,
) -> list[dict]:
    result = (
        stages.get("place_profile", {})
        .get("result", {})
        .get("road")
        or {}
    )
    if not result:
        result = stages.get("road_geometry", {}).get(
            "result",
            {},
        )
    summary = result.get("summary") or {}

    if not summary.get("road_detected"):
        return []

    text = (
        f"Дорога: {summary.get('direction')}; "
        f"линия схода: {summary.get('vanishing_ratio')}; "
        f"кадров с разметкой: {summary.get('marking_frames')}"
    )

    return [{
        "kind": "road_geometry",
        "label": "Геометрия видимой дороги",
        "text": text,
        "confidence": float(
            summary.get("confidence", 0.3)
        ),
        "country_hints": {},
        "start": 0.0,
        "end": duration,
        "artifact": None,
        "frame_artifact": None,
        "details": {
            "summary": summary,
        },
    }]


WATER_SOUND_KINDS = frozenset({
    "water",
    "waterfall",
    "stream",
    "river",
    "lake",
    "ocean",
    "sea",
    "boat",
    "sailboat",
    "motorboat",
    "water_vehicle",
})


def _audio_evidence(
    stages: dict,
    duration: float,
) -> tuple[list[dict], list[dict]]:
    result = stages.get("audio_structure", {}).get(
        "result",
        {},
    )
    summary = result.get("sound_summary") or []
    profile = result.get("profile") or {}
    rejected = list(result.get("rejected_sounds") or [])
    visual_water = _visual_water(stages)

    evidence = []

    # 1. Семантические звуки — только прошедшие пороги уверенности и
    # длительности. Водные классы дополнительно сверяются со сценой:
    # мягкие визуальные признаки не подтверждают воду.
    for item in summary[:8]:
        raw_kind = str(item.get("kind") or "")
        kind = raw_kind.casefold().replace(" ", "_").replace(",", "")
        is_water = (
            kind in WATER_SOUND_KINDS
            or kind.startswith("water")
            or kind.startswith("boat")
            or kind.startswith("sailboat")
            or kind.startswith("motorboat")
        )

        if item.get("accepted") is False:
            continue

        if is_water and not visual_water:
            rejected.append({
                "label_ru": item.get("label_ru"),
                "kind": raw_kind,
                "total_seconds": item.get("duration_seconds")
                or item.get("total_seconds"),
                "max_confidence": item.get("max_confidence"),
                "reason": "вода в кадрах не обнаружена",
                "origin": "sound_event",
            })
            continue

        details = {
            "sound_kind": raw_kind,
            "importance": item.get("importance"),
            "intervals": item.get("intervals", [])[:5],
            "duration_seconds": item.get("duration_seconds")
            or item.get("total_seconds"),
            "origin": "audio_semantic",
        }

        if is_water:
            details["visual_water_confirmed"] = True

        evidence.append({
            "kind": "sound_event",
            "label": (
                f"Идентифицированный звук: "
                f"{item['label_ru']}"
            ),
            "text": (
                f"«{item['label_ru']}» — "
                f"{item['count']} участк., "
                f"суммарно {item['total_seconds']} с"
            ),
            "confidence": min(
                0.85,
                float(item.get("max_confidence") or 0.3),
            ),
            "country_hints": {},
            "start": 0.0,
            "end": duration,
            "artifact": None,
            "frame_artifact": None,
            "details": details,
        })

    # 2. Общий профиль — низкий приоритет
    if profile:
        evidence.append({
            "kind": "audio_profile",
            "label": "Акустическая обстановка",
            "text": (
                f"Фон: {profile.get('environment')}; "
                f"тишина "
                f"{profile.get('silence_ratio', 0) * 100:.0f}%"
            ),
            "confidence": 0.2,
            "country_hints": {},
            "start": 0.0,
            "end": duration,
            "artifact": None,
            "frame_artifact": None,
            "details": {
                "environment": profile.get("environment"),
                "silence_ratio": profile.get("silence_ratio"),
                "loud_ratio": profile.get("loud_ratio"),
            },
        })

    return evidence, rejected


def _visual_water(stages: dict) -> bool:
    """Уверенная сегментация воды, а не мягкий признак поверхности."""

    result = stages.get("visual_analysis", {}).get("result", {})
    method = str(result.get("method") or "").lower()

    if "segformer" not in method:
        return False

    labels = {"water", "river", "lake", "sea", "вода", "река", "озеро"}

    for frame in result.get("frames") or []:
        for item in frame.get("objects") or []:
            label = str(
                item.get("label") or item.get("label_ru") or ""
            ).casefold()

            if label not in labels:
                continue

            if float(item.get("confidence") or 0.0) >= 0.5:
                return True

    return False

def _scene_evidence(
    stages: dict,
    duration: float,
) -> list[dict]:
    result = stages.get("visual_analysis", {}).get(
        "result",
        {},
    )
    if not result:
        result = stages.get("scene_objects", {}).get(
            "result",
            {},
        )
    frames = result.get("frames", [])

    if not frames:
        return []

    counts = Counter()

    for frame in frames:
        for item in frame.get("objects", []):
            label = item.get("label_ru") or item.get(
                "label"
            )

            if label:
                counts[str(label)] += 1

    if not counts:
        return []

    readable = ", ".join(
        f"{label} ({count} кадр.)"
        for label, count in counts.most_common(8)
    )

    return [{
        "kind": "scene_profile",
        "label": "Визуальные объекты сцены",
        "text": f"В кадрах видны: {readable}",
        "confidence": 0.35,
        "country_hints": {},
        "start": 0.0,
        "end": duration,
        "artifact": None,
        "frame_artifact": None,
        "details": {
            "method": result.get("method"),
            "objects": dict(counts),
        },
    }]


def _structure_evidence(
    stages: dict,
    duration: float,
) -> list[dict]:
    result = stages.get("structure", {}).get(
        "result",
        {},
    )
    groups = result.get("text_groups") or []

    if not groups:
        return []

    readable = "; ".join(
        f"{item['text'][:60]} ×{item['count']}"
        for item in groups[:5]
    )

    return [{
        "kind": "repetition",
        "label": "Повторяющиеся надписи",
        "text": f"Повторы в кадре: {readable}",
        "confidence": 0.3,
        "country_hints": {},
        "start": 0.0,
        "end": duration,
        "artifact": None,
        "frame_artifact": None,
        "details": {
            "groups": len(groups),
        },
    }]


def _landmark_evidence(
    stages: dict,
    duration: float,
) -> list[dict]:
    """Архитектурные ориентиры: усадьба, церковь, фундамент, тропинка.

    ``visual_analysis`` уже сводит кадры и речевые claim'ы в
    ``landmarks``. Здесь они становятся локационной уликой типа
    ``estate``: движок получает не просто «здание», а класс места —
    двухэтажную каменную усадьбу. Церковь, названная только в речи,
    остаётся версией с явной пометкой.
    """

    result = stages.get("visual_analysis", {}).get(
        "result",
        {},
    )
    if not result:
        result = stages.get("visual_profile", {}).get(
            "result",
            {},
        )

    items = result.get("landmarks") or []

    if not isinstance(items, list) or not items:
        return []

    by_kind = {
        str(item.get("kind")): item
        for item in items
        if isinstance(item, dict) and item.get("kind")
    }
    manor = by_kind.get("manor")

    if not manor:
        return []

    church = by_kind.get("church")
    path = by_kind.get("path")
    foundation = by_kind.get("foundation")
    season = by_kind.get("season")

    parts = [str(
        manor.get("label_ru") or "двухэтажная каменная усадьба"
    )]
    floors = manor.get("floors")

    if floors:
        parts.append(f"{floors} этажа")

    features = [
        str(value)
        for value in (manor.get("features") or [])
        if value
    ]

    if features:
        parts.append("признаки: " + ", ".join(features[:5]))

    if church:
        church_label = str(church.get("label_ru") or "церковь")

        if not church.get("visual_confirmed"):
            church_label += " — версия по речи"

        parts.append(church_label)

    if foundation:
        parts.append(str(
            foundation.get("label_ru") or "фундамент"
        ))

    if path:
        parts.append(str(path.get("label_ru") or "тропинка"))

    if season:
        parts.append(str(season.get("label_ru") or "сезон по речи"))

    timestamps = [
        float(value)
        for value in (manor.get("timestamps") or [])
        if isinstance(value, (int, float))
    ]
    start = min(timestamps) if timestamps else 0.0
    end = max(timestamps) if timestamps else float(duration)
    confidence = 0.85 if manor.get("visual_confirmed") else 0.5

    return [{
        "kind": "estate",
        "label": "Двухэтажная каменная усадьба",
        "text": "Усадьба: " + "; ".join(parts),
        "confidence": confidence,
        "country_hints": {},
        "start": start,
        "end": end,
        "artifact": manor.get("best_artifact"),
        "frame_artifact": manor.get("best_artifact"),
        "details": {
            "origin": "landmarks",
            "manor": manor,
            "church": church,
            "path": path,
            "foundation": foundation,
            "season": season,
            "visual_confirmed": bool(
                manor.get("visual_confirmed")
            ),
            "speech_backed": bool(
                manor.get("quote")
                or (church or {}).get("quote")
            ),
        },
    }]


def _merge(evidence: list[dict]) -> list[dict]:
    merged = {}

    for item in evidence:
        key = (
            item["kind"],
            " ".join(str(item["text"]).casefold().split()),
        )

        if key not in merged:
            item["occurrences"] = 1
            merged[key] = item
            continue

        existing = merged[key]
        existing["occurrences"] += 1
        existing["start"] = min(
            float(existing.get("start", 0.0)),
            float(item.get("start", 0.0)),
        )
        existing["end"] = max(
            float(existing.get("end", 0.0)),
            float(item.get("end", 0.0)),
        )

        if not existing.get("artifact") and item.get(
            "artifact"
        ):
            existing["artifact"] = item["artifact"]

        if not existing.get("frame_artifact") and item.get(
            "frame_artifact"
        ):
            existing["frame_artifact"] = item[
                "frame_artifact"
            ]

    return sorted(
        merged.values(),
        key=lambda item: (
            float(item.get("start", 0.0)),
            item["kind"],
        ),
    )


def _limit(evidence: list[dict]) -> list[dict]:
    limits = {
        "place_mention": 40,
        "address": 40,
        "phone": 30,
        "link": 30,
        "business": 40,
        "transport": 25,
        "units": 15,
        "language": 5,
        "coordinates": 20,
    }

    counts = Counter()
    result = []

    for item in evidence:
        kind = item["kind"]
        limit = limits.get(kind, 20)

        if counts[kind] >= limit:
            continue

        counts[kind] += 1
        result.append(item)

    return result


def _profile(stages: dict) -> dict:
    visual_result = stages.get("visual_analysis", {}).get(
        "result",
        {},
    )
    if not visual_result:
        visual_result = stages.get("visual_profile", {}).get(
            "result",
            {},
        )
    visual = visual_result.get("profile") or {}

    road_result = (
        stages.get("place_profile", {})
        .get("result", {})
        .get("road")
        or {}
    )
    if not road_result:
        road_result = stages.get("road_geometry", {}).get(
            "result",
            {},
        )
    road = road_result.get("summary") or {}

    audio = stages.get("audio_structure", {}).get(
        "result",
        {},
    ).get("profile") or {}

    scene = visual_result or stages.get("scene_objects", {}).get(
        "result",
        {},
    )

    metadata = stages.get("metadata", {}).get(
        "result",
        {},
    )

    structure = stages.get("structure", {}).get(
        "result",
        {},
    )

    return {
        "visual": visual,
        "road": road,
        "audio": audio,
        "scene": {
            "method": scene.get("method"),
            "sampled_frames": scene.get(
                "sampled_frames"
            ),
            "successful_frames": scene.get(
                "successful_frames"
            ),
        },
        "structure": {
            "text_groups": len(
                structure.get("text_groups") or []
            ),
            "compared_frames": structure.get(
                "compared_frames"
            ),
        },
        "device": metadata.get("device"),
        "created_at": metadata.get("created_at"),
        # Сезон — только по сцене, а не по дате файла.
        "season": visual.get("season"),
    }


def _build_observations(
    evidence: list[dict],
    duration: float,
) -> list[dict]:
    observations = []

    for item in evidence[:MAX_OBSERVATIONS]:
        start = float(item.get("start", 0.0))
        end = float(item.get("end", 0.0))

        observations.append(
            observation(
                source="location_evidence",
                start=max(0.0, min(start, duration or start)),
                end=max(
                    start,
                    min(end, duration or end),
                ),
                text=(
                    f"{item['label']}: {item['text']}"
                )[:2000],
                artifact=item.get("artifact"),
                frame_artifact=item.get("frame_artifact"),
                extractor=(
                    f"location-fusion:{item['kind']}"
                ),
                data={
                    "kind": item["kind"],
                    "origin": item.get("details", {}).get(
                        "origin",
                    ),
                    "confidence": item.get("confidence"),
                    "country_hints": item.get(
                        "country_hints",
                        {},
                    ),
                    "occurrences": item.get(
                        "occurrences",
                        1,
                    ),
                    "requires_review": item["kind"] not in (
                        "coordinates",
                    ),
                    **item.get("details", {}),
                },
            )
        )

    return observations


