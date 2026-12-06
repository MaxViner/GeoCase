"""Endpoint интеграции с потоком Koda Desktop (Flows β).

Транспортный слой: собирает payload задания, вызывает webhook
потока, маппит ответ в поля ввода и (по умолчанию) сразу пересчитывает
привязку к карте. Гео-логика — в сервисе, здесь только права,
ошибки и формат ответа.

``GET  /api/jobs/{id}/koda-flow/status``  — настройки интеграции.
``GET  /api/jobs/{id}/koda-flow/prompt``  — промпт и схема для блока «Агент».
``POST /api/jobs/{id}/koda-flow/preview`` — payload без сетевого вызова.
``POST /api/jobs/{id}/koda-flow``         — вопрос потоку + пересчёт.
``GET  /api/jobs/{id}/koda-flow/last``    — последний ответ без вызова.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core.jobs import load_job, mutate_job
from app.services.aiService.kodaFlow import client as flow_client
from app.services.aiService.kodaFlow import flowConfig
from app.services.aiService.kodaFlow.mapper import map_answer
from app.services.aiService.kodaFlow.prompt import SYSTEM, schema_text
from app.services.aiService.kodaFlow.service import (
    FlowUnavailable,
    build_job_payload,
)
from app.services.mapLocalizationService import recount
from app.services.mapLocalizationService.recount import MapSearchBusy
from app.storage import StorageService


router = APIRouter(prefix="/api/jobs", tags=["koda-flow"])


class FlowAskRequest(BaseModel):
    """Параметры вызова потока."""

    max_frames: int | None = Field(default=None, ge=1, le=12)
    include_base64: bool | None = None
    apply: bool = True
    replace_overrides: bool = False
    use_network: bool | None = None


@router.get("/{job_id}/koda-flow/status")
def flow_status(job_id: str) -> dict:
    """Настройки интеграции и схема ответа для сборки потока."""

    load_job(job_id)

    return {
        **flowConfig.public_status(),
        "system": SYSTEM,
        "schema": schema_text(),
        "hint": (
            "Соберите в Koda Desktop поток: Webhook → Агент → Ответ "
            "на webhook. В блоке «Агент» задайте промпт из /prompt, "
            "схему ответа — из schema, вложения кадров — из поля "
            "path payload'а."
        ),
    }


@router.get("/{job_id}/koda-flow/prompt")
def flow_prompt(job_id: str) -> dict:
    """Готовый промпт для вставки в блок «Агент»."""

    try:
        built = build_job_payload(job_id, max_frames=1)

    except FlowUnavailable as error:
        raise HTTPException(503, str(error)) from None

    return {
        "system": SYSTEM,
        "prompt": built["prompt"],
        "schema": schema_text(),
    }


@router.post("/{job_id}/koda-flow/preview")
def flow_preview(
    job_id: str,
    payload: FlowAskRequest,
) -> dict:
    """Что уйдёт в поток: payload и промпт, без сетевого вызова."""

    try:
        built = build_job_payload(
            job_id,
            max_frames=payload.max_frames,
            include_base64=payload.include_base64,
        )

    except FlowUnavailable as error:
        raise HTTPException(503, str(error)) from None

    return {
        "payload": built["payload"],
        "prompt": built["prompt"],
        "system": SYSTEM,
        "schema": schema_text(),
        "frames": [
            {
                "timestamp": frame.get("timestamp"),
                "artifact": frame.get("artifact"),
                "path": frame.get("path"),
                "url": frame.get("url"),
                "size": frame.get("size"),
            }
            for frame in built["frames"]
        ],
    }


@router.post("/{job_id}/koda-flow")
def flow_ask(
    job_id: str,
    payload: FlowAskRequest,
) -> dict:
    """Отправить кадры и описание в поток, получить гипотезы.

    По умолчанию ответ сразу применяется к полям ввода
    map_localization и пересчитывает точку/область на карте.
    """

    return run_flow_ask(job_id, payload)


def run_flow_ask(job_id: str, payload: FlowAskRequest) -> dict:
    """Ядро вызова потока: payload → webhook → overrides → пересчёт.

    Вынесено из endpoint, чтобы единый «спросить AI» маршрут
    (``location_prompt``) использовал тот же код без дублирования.
    HTTP-коды ошибок те же, что у ``POST /{job_id}/koda-flow``.
    """

    try:
        built = build_job_payload(
            job_id,
            max_frames=payload.max_frames,
            include_base64=payload.include_base64,
        )

    except FlowUnavailable as error:
        raise HTTPException(503, str(error)) from None

    try:
        answer = flow_client.send_request(built["payload"])

    except flow_client.FlowNotConfigured as error:
        raise HTTPException(503, str(error)) from None

    except flow_client.FlowServiceError as error:
        raise HTTPException(502, str(error)) from None

    try:
        mapped = map_answer(answer)

    except ValueError as error:
        raise HTTPException(502, f"Ответ потока не разобрался: {error}") from None

    _save_artifact(built, answer)
    _remember(job_id, built, mapped)

    result = None
    applied = False

    if payload.apply and mapped["overrides"]:
        try:
            if payload.replace_overrides:
                # Гипотезы потока вытесняют прошлые ручные правки,
                # иначе старые точки останутся на карте.
                def _clear(current: dict) -> None:
                    current["map_search_overrides"] = {}

                mutate_job(job_id, _clear)

            result = recount.recompute(
                job_id,
                overrides=mapped["overrides"],
                use_network=payload.use_network,
            )
            applied = True

        except MapSearchBusy as error:
            raise HTTPException(409, str(error)) from None

        except (ValueError, OSError) as error:
            raise HTTPException(400, str(error)) from None

    return {
        "job_id": job_id,
        "run_id": built["run_id"],
        "answer": answer,
        "hypotheses": mapped["hypotheses"],
        "overrides": mapped["overrides"],
        "notes": mapped["notes"],
        "summary": mapped["summary"],
        "search_queries": mapped["search_queries"],
        "conflicts": mapped["conflicts"],
        "confidence_note": mapped["confidence_note"],
        "applied": applied,
        "frames_sent": len(built["frames"]),
        "prompt": built["prompt"],
        "resolution": (result or {}).get("resolution"),
        "candidates": (result or {}).get("candidates") or [],
        "geojson": (result or {}).get("geojson"),
        "map_search": result,
    }


@router.get("/{job_id}/koda-flow/last")
def flow_last(job_id: str) -> dict:
    """Последний ответ потока без нового вызова."""

    job = load_job(job_id)
    state = job.get("koda_flow") or {}

    if not state:
        raise HTTPException(404, "Поток ещё не вызывался для этого задания.")

    return {
        "status": "ok",
        **state,
        "overrides": state.get("overrides") or {},
        "map_search_overrides": job.get("map_search_overrides") or {},
    }


def _save_artifact(built: dict, answer) -> None:
    """Полный след вызова в runs/<run_id>/ — для разбора ошибок."""

    storage = StorageService.for_run(
        built["job"]["id"],
        built["run_id"],
    )

    try:
        storage.ensure_dirs()
        storage.save_json(
            "koda_flow.json",
            {
                "payload": built["payload"],
                "prompt": built["prompt"],
                "answer": answer,
            },
        )

    except OSError:
        # Артефакт отладочный: без него вызов считается успешным.
        return


def _remember(job_id: str, built: dict, mapped: dict) -> None:
    """Запомнить последний вызов потока в задании (для UI и истории)."""

    def _write(current: dict) -> None:
        previous = current.get("koda_flow") or {}
        history = list(previous.get("history") or [])

        history.append({
            "run_id": built["run_id"],
            "frames": len(built["frames"]),
            "hypotheses": len(mapped["hypotheses"]),
            "summary": mapped["summary"][:300],
        })

        current["koda_flow"] = {
            "last_run_id": built["run_id"],
            "hypotheses": mapped["hypotheses"],
            "overrides": mapped["overrides"],
            "notes": mapped["notes"],
            "summary": mapped["summary"],
            "search_queries": mapped["search_queries"],
            "conflicts": mapped["conflicts"],
            "confidence_note": mapped["confidence_note"],
            "history": history[-10:],
        }

    mutate_job(job_id, _write)


__all__ = ["router"]
