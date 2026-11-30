"""Fuzzy-матчинг имён с единым порогом.

Раньше difflib вызывался в двух модулях с одинаковым cutoff=0.88.
Теперь порог и нормализация живут здесь.
"""

from __future__ import annotations

import difflib

from app.services.ghostMapService.common.textnorm import normalize_name


DEFAULT_CUTOFF = 0.88


def best_match(
    name: str,
    candidates,
    cutoff: float = DEFAULT_CUTOFF,
) -> str | None:
    """Вернуть ближайший ключ из candidates или None."""

    normalized = normalize_name(name)

    if not normalized:
        return None

    matches = difflib.get_close_matches(
        normalized,
        list(candidates),
        n=1,
        cutoff=cutoff,
    )

    return matches[0] if matches else None


def match_name(
    name: str,
    candidates,
    cutoff: float = DEFAULT_CUTOFF,
):
    """Вернуть (ключ, значение) для словаря или (ключ, ключ)."""

    key = best_match(name, candidates, cutoff)

    if key is None:
        return None, None

    if isinstance(candidates, dict):
        return key, candidates[key]

    return key, key


__all__ = ["DEFAULT_CUTOFF", "best_match", "match_name"]
