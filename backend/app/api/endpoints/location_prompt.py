"""Единый вызов «спросить AI про место съёмки».

Фронтенд не знает, кто отвечает: обычный AI-провайдер (Zveno,
RouterAPI) или локальный Koda Desktop (Flows β). Контракт один —
``POST /api/jobs/{id}/location-prompt/ask``; различие только в
поле ``mode`` ответа.

- ``mode="flow"``     — провайдер ``koda``: кадр+улики уходят в
  webhook-поток, ответ приходит синхронно, гипотезы уже готовы.
- ``mode="provider"`` — обычный провайдер: этап ``location_prompt``
  ставится в очередь, результат приедет с опросом задания.

Импортирует ядро из ``koda_flow`` — ни строчки логики не дублируется.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from pydantic import BaseModel, Field

from app.core.executor import retry_stage as retry_stage_job
from app.core.jobs import load_job, mutate_job
from app.services.aiService.aiConfig import get_settings
from app.services.aiService.kodaFlow.flowConfig import (
    is_configured as flow_configured,
)
from app.storage import StorageService

from app.api.endpoints.koda_flow import (
    FlowAskRequest,
    run_flow_ask,
)


router = APIRouter(prefix="/api/jobs", tags=["location-prompt"])


class LocationPromptAskRequest(BaseModel):
    """Параметры вызова — одинаковые для обоих режимов."""

    max_frames: int | None = Field(default=None, ge=1, le=12)
    include_base64: bool | None = None
    apply: bool = True
    replace_overrides: bool = False
    use_network: bool | None = None


class LocationPromptSaveRequest(BaseModel):
    """Пользовательский промпт для этапа location_prompt."""

    prompt: str


@router.post("/{job_id}/location-prompt/ask")
def ask_location_prompt(
    job_id: str,
    payload: LocationPromptAskRequest,
) -> dict:
    """Запустить AI-промпт: поток или обычный провайдер.

    Бэкенд сам определяет режим по текущему ``AI_API_PROVIDER``.
    """

    job = load_job(job_id)

    provider = (get_settings().get("provider") or "").strip().lower()

    if provider == "koda":
        # ──────────────────────────────────────────────────
        # Режим Koda Desktop (Flows β) — поток.
        # ──────────────────────────────────────────────────

        if not flow_configured():
            raise HTTPException(
                503,
                "Koda Desktop не настроен: нет webhook-адреса. "
                "Соберите и активируйте поток в Koda Desktop, "
                "адрес впишите в KODA_FLOW_WEBHOOK_URL.",
            )

        flow_req = FlowAskRequest(
            max_frames=payload.max_frames,
            include_base64=payload.include_base64,
            apply=payload.apply,
            replace_overrides=payload.replace_overrides,
            use_network=payload.use_network,
        )

        try:
            result = run_flow_ask(job_id, flow_req)
        except HTTPException:
            raise

        return {
            "mode": "flow",
            "provider": "koda",
            "status": "completed",
            "prompt": result["prompt"],
            "hypotheses": result["hypotheses"],
            "summary": result["summary"],
            "search_queries": result["search_queries"],
            "notes": result["notes"],
            "conflicts": result["conflicts"],
            "applied": result["applied"],
            "map_search": result["map_search"],
            "resolution": result["resolution"],
            "candidates": result["candidates"],
        }

    # ──────────────────────────────────────────────────
    # Обычный AI-провайдер: очередь стадий.
    # Исключения JobNotFound/JobConflict/JobRejected переводит
    # в HTTP-коды центральный обработчик server.py.
    # ──────────────────────────────────────────────────

    retry_stage_job(job_id, "location_prompt")

    # Текущий промпт (если этап уже был выполнен).
    stage = (job.get("stages") or {}).get("location_prompt") or {}
    stage_result = stage.get("result") or {}
    prompt = stage_result.get("prompt", "")
    hypotheses = stage_result.get("hypotheses") or []

    return {
        "mode": "provider",
        "provider": provider,
        "status": "queued",
        "prompt": prompt,
        "hypotheses": hypotheses,
        "applied": False,
        "map_search": None,
        "resolution": None,
        "candidates": [],
    }


@router.put("/{job_id}/location-prompt/prompt")
def save_location_prompt(
    job_id: str,
    payload: LocationPromptSaveRequest,
) -> dict:
    """Сохранить отредактированный пользователем поисковый промпт.

    Перезаписывает артефакт ``location_prompt.md`` и поле
    ``stages.location_prompt.result.prompt``. Гипотезы и карта
    остаются прежними — меняется только текст задания.
    """

    prompt = payload.prompt.strip()

    if not prompt:
        raise HTTPException(422, "Промпт не может быть пустым.")

    job = load_job(job_id)

    # Путь артефакта берём из самого этапа: стадия пишет
    # location_prompt.md в runs/<run_id>/, и правка должна лечь
    # туда же — иначе ссылка в result разойдётся с файлом.
    storage = StorageService.for_job(job_id)
    stage = (job.get("stages") or {}).get("location_prompt") or {}
    stage_result = stage.get("result") or {}
    artifact = str(stage_result.get("artifact") or "").strip()

    if artifact:
        try:
            artifact_path = storage.resolve(artifact)
        except ValueError:
            artifact_path = storage.folder / "location_prompt.md"
    else:
        artifact_path = storage.folder / "location_prompt.md"

    def edit(job: dict) -> None:
        current = (job.get("stages") or {}).get("location_prompt")

        if not current:
            raise HTTPException(
                409,
                "Этап location_prompt ещё не выполнялся — "
                "сначала запросите промпт у AI.",
            )

        result = current.get("result") or {}
        result["prompt"] = prompt
        result["edited"] = True
        current["result"] = result

    job = mutate_job(job_id, edit)

    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    artifact_path.write_text(prompt, encoding="utf-8")

    return {
        "prompt": prompt,
        "artifact": storage.relative(artifact_path),
        "edited": True,
        "hypotheses": (
            ((job.get("stages") or {}).get("location_prompt") or {})
            .get("result") or {}
        ).get("hypotheses") or [],
        "note": "Промпт сохранён вручную. Гипотезы и карта не менялись.",
    }
