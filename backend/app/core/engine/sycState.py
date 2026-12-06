"""Синхронизация движка и полей карты после каждого чекпоинта.

Пайплайн не должен показывать два разных состояния: одно в досье
гипотез, другое в форме карты. После каждой завершённой стадии core
собирает единый срез — регион, км-столбы, полосу широт, окно даты и
страну — из тех же функций, что заполняют поля карты. Срез хранится в
``job["sync_slice"]`` и доступен фронтенду и диагностике.

Если стадия ``location_evidence`` ещё не запускалась (ранние чекпоинты),
движок считается живьём через ``core.funnel.evaluate_at`` — иначе срез
был бы пуст до самого конца пайплайна.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.services.mapLocalizationService.inputs import collect_inputs


SLICE_FIELDS = (
    "region_query",
    "road_posts",
    "latitude_band",
    "date_window",
    "country",
)


def build_slice(
    stages: dict,
    storage=None,
    *,
    stage: str | None = None,
    overrides: dict | None = None,
) -> dict:
    """Единый срез движка и полей карты на текущий момент."""

    payload = collect_inputs(stages, storage, overrides)
    values = payload.get("values") or {}
    fields = payload.get("fields") or []
    engine = _engine_state(stages)

    return {
        "stage": stage,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "region": values.get("region_query"),
        "road_posts": values.get("road_posts") or [],
        "latitude_band": values.get("latitude_band"),
        "date_window": values.get("date_window"),
        "country": values.get("country"),
        "sources": {
            field_id: (payload.get("sources") or {}).get(field_id)
            for field_id in SLICE_FIELDS
        },
        "fields": {
            item.get("id"): {
                "value": item.get("value"),
                "display": item.get("display"),
                "source": item.get("source"),
                "filled": bool(item.get("filled")),
            }
            for item in fields
            if isinstance(item, dict) and item.get("id")
        },
        "engine": engine,
        "notes": payload.get("notes") or [],
    }


def update_job_slice(job: dict, stage: str) -> dict:
    """Записать срез и снимок воронки в задание.

    Никогда не роняет завершение стадии.
    """

    from app.storage import StorageService

    job_id = job.get("id")
    storage = StorageService.for_job(job_id) if job_id else None
    stages = job.get("stages") or {}
    slice_data = build_slice(
        stages,
        storage,
        stage=stage,
        overrides=job.get("map_search_overrides") or None,
    )
    job["sync_slice"] = slice_data

    snapshot = funnel_snapshot(stage, slice_data.get("engine") or {})
    job.setdefault("funnel_snapshots", []).append(snapshot)

    return slice_data


def _engine_state(stages: dict) -> dict:
    """Срез движка: досье после location_evidence, иначе живой evaluate."""

    dossier = _dossier(stages)

    if not dossier:
        dossier = _live_engine(stages)

    return {
        "band": dossier.get("band"),
        "date_window": dossier.get("date_window"),
        "conflicts": dossier.get("conflicts") or [],
        "funnel": dossier.get("funnel"),
        "narrowing_note": dossier.get("narrowing_note"),
        "hypotheses": [
            {
                "id": item.get("id"),
                "region": item.get("region"),
                "bbox": item.get("bbox"),
                "geometry": item.get("geometry"),
                "confidence": item.get("confidence"),
                "band_label": item.get("band_label"),
                "manual": bool(item.get("manual")),
                "hard_evidence": item.get("hard_evidence"),
                "next_check": item.get("next_check"),
            }
            for item in (dossier.get("hypotheses") or [])[:6]
            if isinstance(item, dict)
        ],
    }


def funnel_snapshot(stage: str | None, engine: dict) -> dict:
    """Снимок воронки (ТЗ 1.3.2): числовая метрика сужения на чекпоинте."""

    funnel = engine.get("funnel") or {}

    return {
        "stage": stage,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "band_width_km": funnel.get("band_width_km"),
        "prior_band_width_km": funnel.get("prior_band_width_km"),
        "band_area_km2": funnel.get("band_area_km2"),
        "prior_area_km2": funnel.get("prior_area_km2"),
        "bbox": funnel.get("bbox"),
        "narrowed": bool(funnel.get("narrowed")),
        "note": funnel.get("note") or "",
        # P0 (TZ_ZONE_CHANNELS §2): площадь пересечения зон и отбраковка.
        "zone_area_km2": funnel.get("zone_area_km2"),
        "prior_zone_area_km2": funnel.get("prior_zone_area_km2"),
        "zone_active": funnel.get("zone_active"),
        "zone_rejected": funnel.get("zone_rejected"),
        "zone_narrowed": bool(funnel.get("zone_narrowed")),
        "zone_rejections": funnel.get("zone_rejections") or [],
        "top_hypotheses": [
            item.get("id")
            for item in (engine.get("hypotheses") or [])[:3]
        ],
    }


def funnel_progress(snapshots: list) -> str | None:
    """Строка прогресса воронки (ТЗ 1.3.2) по истории снимков.

    Формат: «после metadata: 290 км → после visual_analysis: 133 км
    (сужение)». Априорная (несуженная) полоса помечается явно, чтобы
    не выдавать дефолтный регион за результат анализа.
    """

    parts = []

    for item in snapshots or []:
        if not isinstance(item, dict):
            continue

        stage = item.get("stage")
        width = item.get("band_width_km")

        if not stage or width is None:
            continue

        try:
            width_km = float(width)
        except (TypeError, ValueError):
            continue

        marker = " (сужение)" if item.get("narrowed") else " (априор)"
        parts.append(f"после {stage}: {width_km:.0f} км{marker}")

    if not parts:
        return None

    return " → ".join(parts)


def _dossier(stages: dict) -> dict:
    result = (stages.get("location_evidence") or {}).get("result") or {}
    dossier = result.get("dossier")

    return dossier if isinstance(dossier, dict) else {}


def _live_engine(stages: dict) -> dict:
    """Живой прогон движка до location_evidence. Сбой не роняет срез."""

    try:
        from app.core.funnel import evaluate_at

        duration = _duration(stages)

        return evaluate_at(stages, duration)

    except Exception:
        return {}


def _duration(stages: dict) -> float:
    result = (stages.get("prepare") or {}).get("result") or {}
    value = result.get("duration")

    try:
        return float(value or 0.0)

    except (TypeError, ValueError):
        return 0.0


__all__ = [
    "build_slice",
    "funnel_snapshot",
    "update_job_slice",
    "SLICE_FIELDS",
]
