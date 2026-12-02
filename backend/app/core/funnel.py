"""Funnel checkpoints: lightweight evidence collection + engine evaluate.

Called after each heavy pipeline stage to produce a live engine state
and funnel metrics (band width, narrowing note) for the report and
map slice, before the dedicated ``location_evidence`` stage has run.

It reuses location.py's pure collectors WITHOUT Nominatim/network
validation (fast path). Toponyms are marked ``unchecked`` so the
engine gate (``_is_location_evidence``) lets them pass
(unverified passes; ``unknown``/``rejected`` do not).
"""

from __future__ import annotations

from app.core.evidence.contract import build_context, ensure_contract
from app.core.engine.engine import evaluate as engine_evaluate
from app.services.geoInspectService.location import (
    _audio_evidence,
    _limit,
    _merge,
    _metadata_coordinates,
    _metadata_context,
    _profile,
    _road_evidence,
    _scene_evidence,
    _structure_evidence,
    _text_origins,
    _visual_evidence,
)
from app.services.geoInspectService.geo import extract_text_evidence
from app.services.weakCluesService.service import collect_weak_clues


def _mark_unchecked(found: dict) -> None:
    """Помечает топоним как «не проверено» (нет сети в чекпоинте)."""

    details = found.setdefault("details", {})
    if details.get("validation") in ("unknown", "rejected"):
        details["validation"] = "unchecked"
        found["details"] = details


def collect_checkpoint_evidence(stages: dict, duration: float) -> list[dict]:
    """Накопительные улики со всех завершённых стадий (без сети)."""

    evidence: list[dict] = []

    # 1. Текстовые упоминания (речь, метаданные, OCR) — без валидатора
    for item, source_name in _text_origins(stages):
        text = str(item.get("text", "")).strip()
        if not text:
            continue
        for found in extract_text_evidence(text, source_name):
            found["start"] = float(item.get("start", 0.0))
            found["end"] = float(item.get("end", 0.0))
            found["artifact"] = item.get("artifact")
            found["frame_artifact"] = item.get("frame_artifact")
            found["origin_observation_id"] = item.get("id")
            _mark_unchecked(found)
            evidence.append(found)

    # 2. GPS + устройство + дата файла (метаданные)
    evidence.extend(_metadata_coordinates(stages, duration))
    evidence.extend(_metadata_context(stages, duration))

    # 3. Визуальный профиль и геометрия дороги
    evidence.extend(_visual_evidence(stages, duration))
    evidence.extend(_road_evidence(stages, duration))

    # 4. Звуковые события
    audio_evidence, _ = _audio_evidence(stages, duration)
    evidence.extend(audio_evidence)

    # 5. Сцена и повторяющиеся надписи
    evidence.extend(_scene_evidence(stages, duration))
    evidence.extend(_structure_evidence(stages, duration))

    # 6. Слабые улики (фенология, птицы, км-столбы)
    evidence.extend(collect_weak_clues(stages, duration))

    evidence = _merge(evidence)
    evidence = _limit(evidence)

    return evidence


def evaluate_at(stages: dict, duration: float) -> dict:
    """Запустить движок на накопленном досье после чекпоинта.

    Возвращает результат engine.evaluate (гипотезы + funnel-метрики).
    Никаких вызовов Nominatim — безопасно вызывать после любой стадии.
    """

    evidence = collect_checkpoint_evidence(stages, duration)

    profile = _profile(stages)
    # Сырые улики коллекторов несут kind/details, но не implies.
    # Достраиваем контракт (GPS → узкий bbox ±0.05 и т.д.), иначе
    # движок на чекпоинте видит пустые implies и не сужает область.
    evidence = ensure_contract(evidence, duration, profile)
    context = build_context(profile, duration)

    result = engine_evaluate(evidence, context)
    result["_evidence_count"] = len(evidence)
    return result
