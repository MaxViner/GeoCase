"""Критерии раннего выхода и остановки воронки (ТЗ 1.2.2–1.2.5).

Воронка закрывается только при выполнении ВСЕХ условий сразу:
- уверенность топ-гипотезы не ниже порога;
- область достаточно узкая (большая сторона bbox ≤ порога);
- отрыв от второй гипотезы по LL больше margin;
- в группе топ-гипотезы нет конфликтов;
- минимум две ортогональные группы улик поддерживают вывод.

Выходить разрешено только на валидированных «жёстких» уликах (GPS,
подтверждённый адрес, км-столб с точкой OSM). Широкие каналы —
фенология, ареалы, визуальный профиль — сужают полосу, но воронку
не закрывают. Валидированная жёсткая улика считается достаточным
ортогональным покрытием: это не одно необоснованное заявление.
"""

from __future__ import annotations

import math

from app.config import (
    EARLY_EXIT_MAX_AREA_SIDE_KM,
    EARLY_EXIT_MIN_CONFIDENCE,
    EARLY_EXIT_MIN_GROUPS,
    EARLY_EXIT_MIN_LL_MARGIN,
    FUNNEL_EARLY_EXIT_ENABLED,
)
from app.core.funnel import evaluate_at


HARD_LABELS = {
    "gps": "GPS в метаданных",
    "address": "подтверждённый справочником адрес",
    "km_post_match": "км-столб, сопоставленный с точкой OSM",
}


def _number(value, default=0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default

    return number if math.isfinite(number) else default


def _duration(stages: dict) -> float:
    result = (stages or {}).get("prepare", {}).get("result") or {}

    return _number(result.get("duration"), 0.0)


def _thresholds(options: dict | None) -> dict:
    options = options or {}

    return {
        "min_confidence": _number(
            options.get("early_exit_min_confidence"),
            EARLY_EXIT_MIN_CONFIDENCE * 100,
        ) / 100,
        "max_area_side_km": _number(
            options.get("early_exit_max_area_km"),
            EARLY_EXIT_MAX_AREA_SIDE_KM,
        ),
        "min_ll_margin": _number(
            options.get("early_exit_min_margin"),
            EARLY_EXIT_MIN_LL_MARGIN,
        ),
        "min_groups": max(
            1,
            int(_number(
                options.get("early_exit_min_groups"),
                EARLY_EXIT_MIN_GROUPS,
            )),
        ),
    }


def decide(
    job: dict,
    *,
    engine_result: dict | None = None,
) -> dict:
    """Проверить, можно ли закрыть воронку после текущей стадии."""

    options = (job or {}).get("options") or {}
    enabled = options.get(
        "funnel_early_exit",
        FUNNEL_EARLY_EXIT_ENABLED,
    )

    if not bool(enabled):
        return {
            "closed": False,
            "reason": "ранний выход выключен: полный прогон",
            "skipped_stages": [],
        }

    stages = (job or {}).get("stages") or {}
    result = engine_result

    if result is None:
        result = evaluate_at(stages, _duration(stages))

    hypotheses = result.get("hypotheses") or []

    if not hypotheses:
        return {"closed": False, "reason": "нет гипотез"}

    top = hypotheses[0]
    hard = top.get("hard_evidence")
    thresholds = _thresholds(options)

    if not hard:
        return {
            "closed": False,
            "reason": (
                "топ-гипотеза не опирается на валидированную улику "
                "(GPS, подтверждённый адрес или км-столб OSM)"
            ),
            "hard_evidence": None,
        }

    confidence = _number(top.get("confidence"), 0.0)
    funnel = result.get("funnel") or {}
    side_km = _number(funnel.get("band_width_km"), math.inf)
    groups = set(top.get("orthogonal_groups") or [])
    coverage = max(
        len(groups),
        thresholds["min_groups"] if hard else 0,
    )

    second_ll = (
        _number(hypotheses[1].get("ll"), 0.0)
        if len(hypotheses) > 1
        else -math.inf
    )
    margin = _number(top.get("ll"), 0.0) - second_ll
    conflicts = list(top.get("conflicts") or []) + list(
        result.get("conflicts") or []
    )

    checks = {
        "confidence": confidence >= thresholds["min_confidence"],
        "area": side_km <= thresholds["max_area_side_km"],
        "margin": margin >= thresholds["min_ll_margin"],
        "no_conflicts": not conflicts,
        "coverage": coverage >= thresholds["min_groups"],
    }

    if not all(checks.values()):
        failed = [
            name for name, passed in checks.items() if not passed
        ]
        return {
            "closed": False,
            "reason": "не выполнены условия: " + ", ".join(failed),
            "checks": checks,
            "hard_evidence": hard,
        }

    label = HARD_LABELS.get(hard, hard)
    area = _number(funnel.get("band_area_km2"), 0.0)
    area_text = (
        f", область {area:.0f} км²"
        if area > 0
        else f", сторона области {side_km:.0f} км"
    )

    return {
        "closed": True,
        "stage": job.get("funnel_closed_stage"),
        "hard_evidence": hard,
        "confidence": round(confidence, 3),
        "area_km2": area or None,
        "area_side_km": side_km,
        "checks": checks,
        "reason": (
            f"воронка закрыта: {label}{area_text}; "
            "ранний выход по валидированной улике"
        ),
    }


def mark_closed(job: dict, decision: dict, stage: str) -> None:
    """Записать в job.json факт остановки (1.2.4)."""

    decision = dict(decision)
    decision["stage"] = stage
    job["funnel_closed"] = decision
    job["funnel_closed_stage"] = stage
    job["report_shortened"] = True


def skip_note(decision: dict) -> str:
    """Текст для остановленных стадий: «skipped: причина»."""

    reason = str(decision.get("reason") or "воронка закрыта")
    stage = decision.get("stage") or "?"

    return (
        f"skipped: воронка закрыта на стадии {stage} — {reason}. "
        "Полный прогон доступен при выключенном раннем выходе."
    )


__all__ = [
    "HARD_LABELS",
    "decide",
    "mark_closed",
    "skip_note",
]
