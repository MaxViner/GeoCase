"""Движок гипотез: улики → ранжированные гипотезы о месте съёмки."""

from app.core.engine.engine import (
    CANDIDATE_CHECKS,
    CHANNEL_TYPES,
    GENERIC_RULE,
    GROUPS,
    LOCATION_RULES,
    LR_NEG,
    LR_POS,
    MAX_HYPOTHESES,
    RULES,
    fallback_priors,
    normalize_evidence,
    run,
    score,
)

__all__ = [
    "CANDIDATE_CHECKS",
    "CHANNEL_TYPES",
    "GENERIC_RULE",
    "GROUPS",
    "LOCATION_RULES",
    "LR_NEG",
    "LR_POS",
    "MAX_HYPOTHESES",
    "RULES",
    "fallback_priors",
    "normalize_evidence",
    "run",
    "score",
]
