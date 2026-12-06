"""Стадия map_localization: привязка к карте и область поиска.

Оркестрация: поля ввода (inputs) → априорные полосы (priors) →
сетевой геокод (geocode) → решение «точка или область» (engine).
Стадия завершает цепочку анализа: она использует всё, что наработки
предыдущие этапы, и ничего не считает заново по видео.

Сеть опциональна и деградирует честно: без Nominatim/OSM остаются
полосы и улики, уже проверенные ранее.
"""

from __future__ import annotations

import json
import time

from app.core.engine.conclusions.evidence.contract import build_context
from app.services.mapLocalizationService.engine import localize
from app.services.mapLocalizationService.geocode import geocode
from app.services.mapLocalizationService.inputs import (
    collect_inputs,
    load_evidence,
)
from app.services.mapLocalizationService.manual import manual_evidence
from app.services.mapLocalizationService.priors import build_priors
from app.core.engine.conclusions.conclusions import render
from app.core.engine.engine import run as run_engine
from app.storage import StorageService
from app.utils.observations import observation


SCHEMA_VERSION = 1

ARTIFACT_NAME = "map_localization.json"
GEOJSON_NAME = "map_localization.geojson"


def extract_map_localization(
    storage: StorageService,
    stages: dict,
    options: dict | None = None,
    progress=None,
    overrides: dict | None = None,
) -> dict:
    """Собрать привязку к карте по итогам всех этапов."""

    started = time.perf_counter()
    options = options or {}
    tick = progress or (lambda percent, message=None: None)

    tick(5, "Заполняю поля поиска из результатов этапов")

    payload = collect_inputs(stages, storage, overrides)
    values = payload["values"]

    if overrides:
        values["user_override_fields"] = sorted(overrides)

    tick(25, "Строю априорные полосы и рамку поиска")

    priors = build_priors(values)

    tick(40, "Геокодирую топонимы и км-столбы")

    geo = geocode(values, use_network=bool(values.get("use_network")))

    tick(70, "Сужаю область поиска")

    result = localize(values, geo, priors)

    # Ручные правки полей — такие же улики для движка, только с
    # пониженным весом. Пересчёт идёт по тем же правилам, что и в
    # location_evidence, иначе карта и выводы расходятся.
    engine = _engine_with_manual(stages, storage, payload, geo)

    if engine:
        values["hypotheses"] = engine["hypotheses"]

    timings_ms = int((time.perf_counter() - started) * 1000)

    tick(85, "Сохраняю карту поиска")

    artifact_path = _save_artifact(storage, payload, geo, priors, result)
    geojson_path = _save_geojson(storage, result)

    # Пути в результате — относительные и в POSIX-виде: одинаково
    # работают на Windows и в URL /files/.
    artifact_rel = _relative(storage, artifact_path)
    geojson_rel = _relative(storage, geojson_path)

    if result.get("coordinates") and result.get("resolution") == "point":
        storage.save_result(_final_result(result, artifact_rel))

    observations = _observations(result, values)

    tick(100, result["summary"])

    return {
        "schema_version": SCHEMA_VERSION,
        "resolution": result["resolution"],
        "resolution_label": result["resolution_label"],
        "coordinates": result["coordinates"],
        "area": result["area"],
        "summary": result["summary"],
        "confidence": result["confidence"],
        "confidence_label": result["confidence_label"],
        "candidates": result["candidates"][:8],
        "bands": result["bands"][:6],
        "clusters": result["clusters"][:8],
        "plan": result["plan"],
        "conflicts": result["conflicts"],
        "degradations": result["degradations"],
        "narrowing": result["narrowing"],
        "external_links": result["external_links"],
        "geojson": result["geojson"],
        "hydro": result.get("hydro"),
        "inputs": _inputs_echo(payload),
        "engine": engine,
        "manual_evidence": (engine or {}).get("manual_evidence") or [],
        "artifact": artifact_rel,
        "geojson_artifact": geojson_rel,
        "timings_ms": timings_ms,
        "observations": observations,
        "note": _note(result, payload),
    }


def _save_artifact(
    storage: StorageService,
    payload: dict,
    geo: dict,
    priors: dict,
    result: dict,
):
    """Полный след стадии: поля, геокод, полосы и решение."""

    document = {
        "schema_version": SCHEMA_VERSION,
        "inputs": _inputs_echo(payload),
        "field_notes": payload.get("notes") or [],
        "priors": priors,
        "geocode": {
            "geocoded_places": geo.get("geocoded_places") or [],
            "geocoded_region": geo.get("geocoded_region"),
            "km_post_matches": geo.get("km_post_matches") or [],
            "degradations": geo.get("degradations") or [],
        },
        "localization": {
            key: value
            for key, value in result.items()
            if key != "geojson"
        },
    }

    return storage.save_json(ARTIFACT_NAME, document)


def _save_geojson(storage: StorageService, result: dict):
    return storage.save_text(
        GEOJSON_NAME,
        json.dumps(
            result.get("geojson") or {"type": "FeatureCollection", "features": []},
            ensure_ascii=False,
            indent=2,
        ),
    )


def _relative(storage: StorageService, path) -> str:
    """Путь относительно папки задания в POSIX-виде."""

    return storage.relative(path).replace("\\", "/")


def _engine_with_manual(
    stages: dict,
    storage: StorageService,
    payload: dict,
    geo: dict,
) -> dict | None:
    """Пересчитать гипотезы с ручными уликами; без правок — None."""

    manual = manual_evidence(
        payload.get("values") or {},
        payload.get("sources") or {},
        geo,
    )

    if not manual:
        return None

    evidence = load_evidence(stages, storage)
    dossier = _dossier(stages)
    profile = dossier.get("profile") or {}
    duration = float(
        (stages.get("prepare") or {}).get("result", {}).get("duration")
        or 0.0
    )
    context = build_context(profile, duration)
    context["countries"] = dossier.get("country_candidates") or []
    result = run_engine(evidence + manual, context)

    from app.core.engine import resolver

    resolver.enrich_result(
        result,
        context,
        use_network=bool((payload.get("values") or {}).get("use_network")),
    )

    return {
        "hypotheses": result.get("hypotheses") or [],
        "summary": render(result),
        "confidence_label": result.get("confidence_label"),
        "date_window": result.get("date_window"),
        "band": result.get("band"),
        "narrowing_note": result.get("narrowing_note"),
        "conflicts": result.get("conflicts") or [],
        "no_data_rationale": result.get("no_data_rationale"),
        "manual_evidence": manual,
    }


def _dossier(stages: dict) -> dict:
    result = (stages.get("location_evidence") or {}).get("result") or {}
    dossier = result.get("dossier")

    return dossier if isinstance(dossier, dict) else {}


def _final_result(result: dict, artifact_path: str) -> dict:
    """Финальный результат задания: координаты и область."""

    coordinates = result.get("coordinates") or {}

    return {
        "schema_version": SCHEMA_VERSION,
        "status": "point" if result.get("resolution") == "point" else "area",
        "latitude": coordinates.get("lat"),
        "longitude": coordinates.get("lon"),
        "radius_km": coordinates.get("radius_km"),
        "bbox": (result.get("area") or {}).get("bbox"),
        "resolution": result.get("resolution"),
        "confidence": result.get("confidence"),
        "confidence_label": result.get("confidence_label"),
        "label": coordinates.get("label"),
        "summary": result.get("summary"),
        "artifact": artifact_path,
    }


def _inputs_echo(payload: dict) -> dict:
    """Компактная копия полей ввода: форма + нормализованные значения."""

    values = payload.get("values") or {}

    return {
        "fields": payload.get("fields") or [],
        "sources": payload.get("sources") or {},
        "values": {
            "gps_points": values.get("gps_points") or [],
            "place_queries": [
                {
                    "text": item.get("text"),
                    "lat": item.get("lat"),
                    "lon": item.get("lon"),
                    "precision": item.get("precision"),
                    "validation": item.get("validation"),
                    "confidence": item.get("confidence"),
                }
                for item in (values.get("place_queries") or [])
                if isinstance(item, dict)
            ],
            "region_query": values.get("region_query"),
            "road_posts": values.get("road_posts") or [],
            "latitude_band": values.get("latitude_band"),
            "date_window": values.get("date_window"),
            "country": values.get("country"),
            "landscape": values.get("landscape") or [],
            "exclude_areas": values.get("exclude_areas") or [],
            "center": values.get("center"),
            "max_radius_km": values.get("max_radius_km"),
            "use_network": bool(values.get("use_network")),
            "river_width_m": values.get("river_width_m"),
            "river_parallel_path": bool(values.get("river_parallel_path")),
        },
    }


def _note(result: dict, payload: dict) -> str:
    """Короткая подпись стадии для очереди и отчёта."""

    parts = [result["summary"]]

    for item in (payload.get("notes") or [])[:2]:
        parts.append(item)

    for item in (result.get("degradations") or [])[:2]:
        parts.append(item)

    return " ".join(parts)[:900]


def _observations(result: dict, values: dict) -> list[dict]:
    """Наблюдения стадии: решение и каждая точка-кандидат."""

    observations = [
        observation(
            source="map_localization",
            start=0.0,
            end=0.0,
            text=result["summary"],
            extractor="map-localization:decision",
            data={
                "resolution": result["resolution"],
                "confidence": result["confidence"],
                "coordinates": result.get("coordinates"),
                "area": result.get("area"),
                "narrowing": result.get("narrowing"),
            },
        ),
    ]

    for item in result.get("candidates") or []:
        timestamp = float(item.get("timestamp") or 0.0)

        observations.append(
            observation(
                source="map_localization",
                start=timestamp,
                end=timestamp,
                text=(
                    f"{item['id']} · {item['label']}: "
                    f"{item['lat']:.5f}, {item['lon']:.5f} "
                    f"±{item['radius_km']:g} км "
                    f"(уверенность {item['confidence']})"
                ),
                artifact=item.get("artifact"),
                extractor=f"map-localization:{item['group']}",
                data={
                    "candidate_id": item["id"],
                    "group": item["group"],
                    "confidence": item["confidence"],
                    "radius_km": item["radius_km"],
                    "in_area": item.get("in_area"),
                    "cluster_id": item.get("cluster_id"),
                    "next_check": item.get("next_check"),
                },
            )
        )

    for item in result.get("plan") or []:
        if item.get("kind") != "fill":
            continue

        observations.append(
            observation(
                source="map_localization",
                start=0.0,
                end=0.0,
                text=f"{item['title']}: {item['detail']}",
                extractor="map-localization:plan",
                data={"kind": item["kind"], "title": item["title"]},
            )
        )

    return observations[:24]


__all__ = ["extract_map_localization", "SCHEMA_VERSION"]
