"""Обратная связь по гипотезам (ТЗ 2.2.3).

Пользователь может подтвердить или опровергнуть гипотезу и указать
фактическую точку. Отзыв сохраняется в ``job.json`` рядом с самой
гипотезой (``stages.location_evidence.result.dossier.hypotheses[].review``)
и при следующем прогоне движка меняет prior_odds: подтверждённая
гипотеза получает ×5, опровергнутая — ×0.1. Это единственный способ,
которым движок «учится» без ML.
"""

from __future__ import annotations

from app.config import MAP_SEARCH_ENABLED
from app.core.engine.engine import evaluate as run_engine
from app.core.engine.resolver import enrich_result
from app.core.engine.conclusions.evidence.contract import build_context
from app.core.jobs import load_job, mutate_job
from app.services.mapLocalizationService.recount import (
    MapSearchBusy,
    _refresh_map_area,
)
from app.services.mapLocalizationService.inputs import load_evidence
from app.core.engine.conclusions.conclusions import render
from app.storage import StorageService
from app.utils.errors import JobNotFound


VALID_STATUSES = ("confirmed", "rejected")


class ReviewRejected(ValueError):
    """Некорректный отзыв о гипотезе."""


def review_hypothesis(
    job_id: str,
    hypothesis_id: str,
    status: str,
    actual_lat: float | None = None,
    actual_lon: float | None = None,
) -> dict:
    """Сохранить отзыв и пересчитать гипотезы с его учётом."""

    if not MAP_SEARCH_ENABLED:
        raise MapSearchBusy(
            "Привязка к карте отключена (MAP_SEARCH_ENABLED=false)."
        )

    status = str(status or "").strip()

    if status not in VALID_STATUSES:
        raise ReviewRejected(
            "Статус должен быть confirmed или rejected."
        )

    if status == "confirmed" and (
        actual_lat is None or actual_lon is None
    ):
        raise ReviewRejected(
            "Для подтверждения укажите actual_lat и actual_lon."
        )

    job = load_job(job_id)
    stages = job.get("stages") or {}
    dossier = (
        (stages.get("location_evidence") or {}).get("result") or {}
    ).get("dossier")

    if not isinstance(dossier, dict):
        raise JobNotFound(
            "Досье гипотез ещё не построено: сначала выполните "
            "location_evidence."
        )

    hypotheses = dossier.get("hypotheses") or []
    target = next(
        (
            item for item in hypotheses
            if isinstance(item, dict)
            and str(item.get("id")) == str(hypothesis_id)
        ),
        None,
    )

    if target is None:
        raise JobNotFound(f"Гипотеза {hypothesis_id} не найдена.")

    target["review"] = {
        "status": status,
        "actual_lat": actual_lat,
        "actual_lon": actual_lon,
    }

    reviews = _reviews(hypotheses)
    evidence = load_evidence(
        stages,
        StorageService.for_job(job_id),
    )
    duration = float(
        (stages.get("prepare") or {}).get("result", {}).get("duration")
        or 0.0
    )

    if evidence:
        profile = dossier.get("profile") or {}
        context = build_context(profile, duration)
        context["countries"] = dossier.get("country_candidates") or []
        context["hypothesis_reviews"] = reviews

        result = run_engine(evidence, context)
        enrich_result(
            result,
            context,
            use_network=bool(
                (job.get("map_search_overrides") or {}).get("use_network")
            ),
        )

        def _update(current: dict) -> None:
            current_dossier = (
                (
                    (current.get("stages") or {})
                    .get("location_evidence", {})
                    .get("result") or {}
                )
                .setdefault("dossier", {})
            )
            current_dossier.update(
                hypotheses=result.get("hypotheses") or [],
                summary=render(result),
                confidence_label=result.get("confidence_label"),
                date_window=result.get("date_window"),
                band=result.get("band"),
                narrowing_note=result.get("narrowing_note"),
                conflicts=result.get("conflicts") or [],
                funnel=result.get("funnel"),
            )

        mutate_job(job_id, _update)
    else:
        def _keep(current: dict) -> None:
            current_dossier = (
                (
                    (current.get("stages") or {})
                    .get("location_evidence", {})
                    .get("result") or {}
                )
                .setdefault("dossier", {})
            )
            for item in current_dossier.get("hypotheses") or []:
                if str(item.get("id")) == str(hypothesis_id):
                    item["review"] = target["review"]

        mutate_job(job_id, _keep)

    _refresh_map_area(
        job_id,
        (job.get("stages") or {}).get("map_area", {}).get("run_id")
        or (job.get("stages") or {}).get("map_localization", {}).get("run_id")
        or "",
    )

    current = load_job(job_id)
    updated = (
        (
            (current.get("stages") or {}).get("location_evidence", {})
            .get("result") or {}
        )
        .get("dossier", {})
        .get("hypotheses") or []
    )

    return next(
        (
            item for item in updated
            if str(item.get("id")) == str(hypothesis_id)
        ),
        {"id": hypothesis_id, **target["review"]},
    )


def _reviews(hypotheses: list[dict]) -> list[dict]:
    reviews = []

    for item in hypotheses or []:
        if not isinstance(item, dict):
            continue

        review = item.get("review")

        if not isinstance(review, dict) or not review.get("status"):
            continue

        reviews.append({
            "id": item.get("id"),
            "statement": item.get("statement"),
            "rule_id": item.get("rule_id"),
            "cluster_id": item.get("cluster_id"),
            **review,
        })

    return reviews


__all__ = [
    "ReviewRejected",
    "VALID_STATUSES",
    "review_hypothesis",
]
