"""Финальная стадия map_area.

Этот этап ничего не вычисляет по видео и не трогает движок гипотез.
Он берёт уже готовые артефакты ``map_localization`` и гипотезы
``location_evidence`` и раскладывает их в презентационный слой для
карты: полосы с честной пометкой «сужено/априор», точки-кандидаты,
план проверки и конфликты. После этой стадии этапов нет.
"""

from __future__ import annotations

import json
import time

from app.storage import StorageService
from app.utils.observations import observation


SCHEMA_VERSION = 1
ARTIFACT_NAME = "map_area.json"
GEOJSON_NAME = "map_area.geojson"


def extract_map_area(
    storage: StorageService,
    stages: dict,
    options: dict | None = None,
    progress=None,
) -> dict:
    """Собрать презентационный слой карты из готовых результатов."""

    del options
    started = time.perf_counter()
    tick = progress or (lambda percent, message=None: None)

    tick(10, "Читаю привязку к карте и гипотезы движка")

    localization = _result(stages, "map_localization")
    dossier = (
        _result(stages, "location_evidence").get("dossier")
        or {}
    )
    hypotheses = dossier.get("hypotheses") or []

    tick(45, "Раскладываю полосы, кандидатов и план проверки")

    bands = _bands(localization, hypotheses)
    candidates = _candidates(localization)
    candidates.extend(_hypothesis_candidates(hypotheses))
    plan = list(localization.get("plan") or [])
    conflicts = _conflicts(localization, hypotheses)

    presentation = {
        "schema_version": SCHEMA_VERSION,
        "resolution": localization.get("resolution") or "no_data",
        "resolution_label": (
            localization.get("resolution_label") or "Нет данных"
        ),
        "summary": localization.get("summary") or (
            "Привязка к карте ещё не рассчитана."
        ),
        "confidence": localization.get("confidence"),
        "confidence_label": (
            localization.get("confidence_label")
            or "оценка уверенности движка"
        ),
        "narrowed": any(item.get("narrowed") for item in hypotheses),
        "band_label": _band_label(hypotheses),
        "bands": bands,
        "candidates": candidates,
        "coordinates": localization.get("coordinates"),
        "area": localization.get("area"),
        "plan": plan,
        "conflicts": conflicts,
        "hypotheses": [
            {
                "id": item.get("id"),
                "statement": item.get("statement"),
                "confidence": item.get("confidence"),
                "confidence_label": "оценка уверенности движка",
                "region": item.get("region"),
                "bbox": item.get("bbox"),
                "band_label": item.get("band_label"),
                "narrowed": item.get("narrowed"),
                "next_check": item.get("next_check"),
                "manual": bool(item.get("manual")),
                "review": item.get("review"),
                "candidates": item.get("candidates") or [],
                "search_queries": item.get("search_queries") or [],
                "supports": item.get("support") or [],
                "contradictions": item.get("contradict") or [],
            }
            for item in hypotheses[:6]
        ],
        "degradations": localization.get("degradations") or [],
        "external_links": localization.get("external_links") or [],
        "source_artifact": localization.get("artifact"),
        "timings_ms": int((time.perf_counter() - started) * 1000),
        "note": (
            "Финальная стадия отображения: полосы, кандидаты и план "
            "взяты из map_localization и гипотез без пересчёта улик."
        ),
    }

    artifact = storage.save_json(ARTIFACT_NAME, presentation)
    geojson = localization.get("geojson") or {
        "type": "FeatureCollection",
        "features": [],
    }
    geojson_path = storage.save_text(
        GEOJSON_NAME,
        json.dumps(geojson, ensure_ascii=False, indent=2),
    )

    presentation["artifact"] = _relative(storage, artifact)
    presentation["geojson_artifact"] = _relative(storage, geojson_path)

    tick(85, "Сохраняю презентационный слой карты")

    observations = [observation(
        source="map_area",
        start=0.0,
        end=0.0,
        text=presentation["summary"],
        extractor="map-area:presentation",
        data={
            "resolution": presentation["resolution"],
            "band_label": presentation["band_label"],
            "narrowed": presentation["narrowed"],
            "candidate_count": len(candidates),
        },
    )]

    tick(100, "Карта области готова")

    return {**presentation, "observations": observations}


def _result(stages: dict, name: str) -> dict:
    result = (stages or {}).get(name, {}).get("result") or {}

    return result if isinstance(result, dict) else {}


def _bands(localization: dict, hypotheses: list[dict]) -> list[dict]:
    """Полосы карты с пометкой сужения из гипотез."""

    result = []

    for item in localization.get("bands") or []:
        if not isinstance(item, dict):
            continue

        band = item.get("band")
        matched = _match_hypothesis(band, hypotheses)
        result.append({
            **item,
            "narrowed": bool(matched.get("narrowed")),
            "label": (
                matched.get("band_label")
                or ("полоса не сужена (априор)"
                    if not matched else item.get("label"))
            ),
            "hypothesis_id": matched.get("id"),
        })

    if result:
        return result

    for item in hypotheses[:6]:
        region = item.get("region")

        if not isinstance(region, (list, tuple)) or len(region) < 2:
            continue

        result.append({
            "id": f"hypo-{item.get('id') or len(result) + 1}",
            "band": [float(region[0]), float(region[1])],
            "narrowed": bool(item.get("narrowed")),
            "label": item.get("band_label"),
            "hypothesis_id": item.get("id"),
            "source": "hypothesis",
        })

    return result


def _match_hypothesis(band, hypotheses: list[dict]) -> dict:
    if not isinstance(band, (list, tuple)) or len(band) < 2:
        return {}

    for item in hypotheses:
        region = item.get("region")

        if not isinstance(region, (list, tuple)) or len(region) < 2:
            continue

        if (
            abs(float(region[0]) - float(band[0])) < 1e-6
            and abs(float(region[1]) - float(band[1])) < 1e-6
        ):
            return item

    return {}


def _candidates(localization: dict) -> list[dict]:
    """Точки-кандидаты в форме, удобной фронтенду."""

    result = []

    for item in localization.get("candidates") or []:
        if not isinstance(item, dict):
            continue

        result.append({
            **item,
            "confidence_label": "оценка уверенности движка",
            "lat": item.get("lat"),
            "lon": item.get("lon"),
            "radius_km": item.get("radius_km"),
        })

    return result[:8]


def _hypothesis_candidates(hypotheses: list[dict]) -> list[dict]:
    """Точки из резолвера гипотез (ТЗ 2.1.2), если карта их не нашла."""

    result = []
    seen = set()

    for hypothesis in hypotheses or []:
        if not isinstance(hypothesis, dict):
            continue

        for item in hypothesis.get("candidates") or []:
            if not isinstance(item, dict):
                continue

            try:
                key = (
                    round(float(item.get("lat")), 5),
                    round(float(item.get("lon")), 5),
                )
            except (TypeError, ValueError):
                continue

            if key in seen:
                continue

            seen.add(key)
            result.append({
                "lat": item.get("lat"),
                "lon": item.get("lon"),
                "label": item.get("label"),
                "source": item.get("source") or "engine",
                "confidence": item.get("score"),
                "confidence_label": "оценка резолвера гипотез",
                "hypothesis_id": hypothesis.get("id"),
                "url": item.get("url"),
            })

            if len(result) >= 8:
                return result

    return result


def _conflicts(localization: dict, hypotheses: list[dict]) -> list[dict]:
    result = list(localization.get("conflicts") or [])

    for item in hypotheses:
        for conflict in item.get("conflicts") or []:
            if conflict not in result:
                result.append(conflict)

    return result


def _band_label(hypotheses: list[dict]) -> str:
    if any(item.get("narrowed") for item in hypotheses):
        return "полоса сужена по уликам"

    return "полоса не сужена (априор)"


def _relative(storage: StorageService, path) -> str:
    return storage.relative(path).replace("\\", "/")


__all__ = ["extract_map_area", "SCHEMA_VERSION"]
