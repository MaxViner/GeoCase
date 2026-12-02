"""Эндпоинты карта-сервиса: поля ввода, пересчёт, слои карты.

Транспортный слой: валидирует запрос, вызывает core (stage/recount)
и отдаёт JSON или GeoJSON. Никакой логики сужения области здесь нет.

``POST /api/jobs/{id}/map-search``      — пересчёт по полям ввода.
``GET  /api/jobs/{id}/map-search``      — текущий результат + поля.
``GET  /api/jobs/{id}/map-search/inputs`` — только поля для формы.
``GET  /api/jobs/{id}/map-search.geojson`` — слои карты.
``DELETE /api/jobs/{id}/map-search/overrides`` — сброс ручных правок.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.core import executor
from app.services.mapLocalizationService import recount
from app.services.mapLocalizationService.recount import MapSearchBusy
from app.services.mapLocalizationService.review import (
    ReviewRejected,
    review_hypothesis,
)
from app.storage import StorageService
from app.utils.errors import JobConflict, JobNotFound


router = APIRouter(prefix="/api/jobs", tags=["map-search"])


class PlaceInput(BaseModel):
    text: str = Field(min_length=2, max_length=200)
    lat: float | None = None
    lon: float | None = None
    precision: str | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)


class PostInput(BaseModel):
    road_ref: str | None = Field(default=None, max_length=32)
    km: float | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)


class CenterInput(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    radius_km: float | None = Field(default=None, gt=0, le=2000)


class MapSearchRequest(BaseModel):
    """Поля ввода для сужения области поиска.

    Переданные поля считаются ручными и перекрывают автозаполнение;
    непереданные остаются такими, как их собрали этапы анализа.
    """

    place_queries: list[PlaceInput | str] | None = None
    region_query: str | None = None
    road_posts: list[PostInput | str] | None = None
    latitude_band: list[float] | None = Field(default=None, min_length=2, max_length=2)
    date_window: list[str] | None = Field(default=None, min_length=2, max_length=2)
    country: str | None = Field(default=None, max_length=64)
    landscape: list[str] | None = None
    exclude_areas: list[list[float]] | None = None
    center: CenterInput | None = None
    max_radius_km: float | None = Field(default=None, gt=0, le=5000)
    use_network: bool | None = None


class HypothesisReviewRequest(BaseModel):
    """Отзыв о гипотезе: подтверждение или опровержение (ТЗ 2.2.3)."""

    status: str = Field(pattern="^(confirmed|rejected)$")
    actual_lat: float | None = Field(default=None, ge=-90, le=90)
    actual_lon: float | None = Field(default=None, ge=-180, le=180)


def _overrides(payload: MapSearchRequest) -> dict:
    """Только явно переданные поля (model_fields_set)."""

    overrides: dict = {}
    given = payload.model_fields_set

    if "place_queries" in given and payload.place_queries is not None:
        overrides["place_queries"] = [
            item if isinstance(item, str) else item.model_dump()
            for item in payload.place_queries
        ]

    if "region_query" in given:
        overrides["region_query"] = payload.region_query

    if "road_posts" in given and payload.road_posts is not None:
        overrides["road_posts"] = [
            item if isinstance(item, str) else item.model_dump()
            for item in payload.road_posts
        ]

    if "latitude_band" in given:
        overrides["latitude_band"] = payload.latitude_band

    if "date_window" in given:
        overrides["date_window"] = payload.date_window

    if "country" in given:
        overrides["country"] = payload.country

    if "landscape" in given and payload.landscape is not None:
        overrides["landscape"] = payload.landscape

    if "exclude_areas" in given and payload.exclude_areas is not None:
        overrides["exclude_areas"] = payload.exclude_areas

    if "center" in given:
        overrides["center"] = (
            payload.center.model_dump() if payload.center else None
        )

    if "max_radius_km" in given:
        overrides["max_radius_km"] = payload.max_radius_km

    if "use_network" in given:
        overrides["use_network"] = payload.use_network

    return overrides


@router.get("/{job_id}/map-search")
def get_map_search(job_id: str) -> dict:
    """Текущая привязка: результат стадии или предпросмотр полей."""

    try:
        return recount.current_state(job_id)

    except JobNotFound:
        raise


@router.post("/{job_id}/map-search")
def post_map_search(
    job_id: str,
    payload: MapSearchRequest,
    use_network: bool | None = Query(default=None),
) -> dict:
    """Пересчитать точку или область по полям ввода."""

    try:
        return recount.recompute(
            job_id,
            overrides=_overrides(payload),
            use_network=use_network,
        )

    except MapSearchBusy as error:
        raise HTTPException(409, str(error)) from None

    except JobNotFound:
        raise

    except (ValueError, OSError) as error:
        raise HTTPException(400, str(error)) from None


@router.post("/{job_id}/hypotheses/{hyp_id}/review")
def post_hypothesis_review(
    job_id: str,
    hyp_id: str,
    payload: HypothesisReviewRequest,
) -> dict:
    """Подтвердить/опровергнуть гипотезу и пересчитать ранжирование."""

    try:
        return review_hypothesis(
            job_id,
            hyp_id,
            payload.status,
            payload.actual_lat,
            payload.actual_lon,
        )

    except ReviewRejected as error:
        raise HTTPException(400, str(error)) from None

    except MapSearchBusy as error:
        raise HTTPException(409, str(error)) from None

    except JobNotFound:
        raise

    except (ValueError, OSError) as error:
        raise HTTPException(400, str(error)) from None


@router.post("/{job_id}/full-run")
def post_full_run(job_id: str) -> dict:
    """Режим «проверить подозреваемого»: догнать пропущенные стадии."""

    try:
        return executor.request_full_run(job_id)

    except JobNotFound:
        raise

    except JobConflict as error:
        raise HTTPException(409, str(error)) from None

    except (ValueError, OSError) as error:
        raise HTTPException(400, str(error)) from None


@router.get("/{job_id}/map-search/inputs")
def get_map_search_inputs(job_id: str) -> dict:
    """Поля ввода для формы: автозаполнение из этапов + ручные правки."""

    try:
        state = recount.current_state(job_id)

    except JobNotFound:
        raise

    result = state.get("result") or {}

    return {
        "status": state.get("status"),
        "inputs": result.get("inputs") or {},
        "overrides": state.get("overrides") or {},
        "resolution": result.get("resolution"),
        "summary": result.get("summary"),
    }


@router.get("/{job_id}/map-search.geojson")
def get_map_search_geojson(job_id: str):
    """Слои карты: рамка, полосы, область, кандидаты, исключений."""

    try:
        state = recount.current_state(job_id)

    except JobNotFound:
        raise

    result = state.get("result") or {}
    geojson = result.get("geojson")

    if not geojson:
        geojson = {"type": "FeatureCollection", "features": []}

    return JSONResponse(
        content=geojson,
        headers={
            "Content-Disposition": f'inline; filename="{job_id}-search.geojson"',
        },
    )


@router.delete("/{job_id}/map-search/overrides")
def clear_map_search_overrides(job_id: str) -> dict:
    """Сбросить ручные правки полей и пересчитать от автозаполнения."""

    try:
        recount.clear_overrides(job_id)

    except MapSearchBusy as error:
        raise HTTPException(409, str(error)) from None

    return {"status": "cleared"}


@router.get("/{job_id}/map-search/artifact")
def get_map_search_artifact(
    job_id: str,
    name: str = Query(default="json", pattern="^(json|geojson)$"),
):
    """Полный след стадии из runs/<run_id>/ (для экспорта и отладки)."""

    try:
        state = recount.current_state(job_id)

    except JobNotFound:
        raise

    result = state.get("result") or {}
    artifact = result.get("artifact") if name == "json" else result.get(
        "geojson_artifact"
    )

    if not artifact:
        raise HTTPException(404, "Артефакт стадии ещё не создан.")

    storage = StorageService.for_job(job_id)

    try:
        path = storage.resolve(artifact)
    except (OSError, ValueError) as error:
        raise HTTPException(404, str(error)) from None

    if not path.is_file():
        raise HTTPException(404, "Файл артефакта не найден.")

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))

    except (OSError, ValueError) as error:
        raise HTTPException(500, f"Артефакт повреждён: {error}") from None

    return JSONResponse(content=payload)
