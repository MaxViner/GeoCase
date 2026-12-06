"""Эндпоинты geo_match: результат стадии и пересчёт.

``GET  /api/jobs/{id}/geo-match``          — текущий результат.
``POST /api/jobs/{id}/geo-match``          — пересчёт по готовым этапам.
``GET  /api/jobs/{id}/geo-match.geojson``  — кандидаты для карты.
``GET  /api/jobs/{id}/geo-match/sketch.png`` — PNG скетча поверх OSM.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.services.geoMatchService.recount import (
    GeoMatchBusy,
    current_state,
    recompute,
)
from app.storage import StorageService
from app.utils.errors import JobNotFound


router = APIRouter(prefix="/api/jobs", tags=["geo-match"])


@router.get("/{job_id}/geo-match")
def get_geo_match(job_id: str) -> dict:
    """Текущее состояние стадии."""

    try:
        return current_state(job_id)

    except JobNotFound:
        raise


@router.post("/{job_id}/geo-match")
def post_geo_match(job_id: str) -> dict:
    """Пересчитать сопоставление с OSM."""

    try:
        return recompute(job_id)

    except GeoMatchBusy as error:
        raise HTTPException(409, str(error)) from None

    except JobNotFound:
        raise

    except (ValueError, OSError) as error:
        raise HTTPException(400, str(error)) from None


@router.get("/{job_id}/geo-match.geojson")
def get_geo_match_geojson(job_id: str) -> dict:
    """GeoJSON кандидатов последнего прогона."""

    try:
        state = current_state(job_id)
    except JobNotFound:
        raise

    result = state.get("result") or {}
    features = []

    for item in result.get("candidates") or []:
        if item.get("lat") is None or item.get("lon") is None:
            continue

        features.append({
            "type": "Feature",
            "properties": {
                "label": item.get("label"),
                "channels": item.get("channels"),
                "confidence": item.get("confidence"),
                "tile_xy": item.get("tile_xy"),
            },
            "geometry": {
                "type": "Point",
                "coordinates": [item["lon"], item["lat"]],
            },
        })

    return {
        "type": "FeatureCollection",
        "features": features,
    }


@router.get("/{job_id}/geo-match/sketch.png")
def get_geo_match_sketch(job_id: str):
    """PNG наложения скетча на OSM."""

    try:
        state = current_state(job_id)
    except JobNotFound:
        raise

    result = state.get("result") or {}
    artifact = result.get("artifact")

    if not artifact:
        raise HTTPException(404, "Артефакт geo_match не найден.")

    storage = StorageService.for_job(job_id)
    run_id = _run_id(artifact)

    if not run_id:
        raise HTTPException(404, "Не удалось определить прогон артефакта.")

    path = StorageService.for_run(job_id, run_id).run_path("geo_match_sketch.png")

    if not path.is_file():
        raise HTTPException(404, "PNG скетча не найден.")

    return FileResponse(path, media_type="image/png")


def _run_id(artifact: str) -> str | None:
    """runs/<run_id>/geo_match.json → run_id."""

    parts = str(artifact).replace("\\", "/").split("/")

    if len(parts) >= 3 and parts[0] == "runs":
        return parts[1]

    return None


__all__ = ["router"]
