"""Нормализация текста и имён населённых пунктов.

Единая точка для ghost-модуля и fuzzy-матчинга: дореформенная
орфография, «ё», украинские «і/ї», твёрдый знак и лишние пробелы.
"""

from __future__ import annotations

import re
import unicodedata


def normalize_name(value: str) -> str:
    """Привести имя НП к сравнимому виду."""

    value = unicodedata.normalize("NFKC", str(value or "")).casefold()
    value = value.replace("ё", "е")
    value = value.replace("ій", "ий")
    value = value.replace("ый", "ий")
    value = re.sub(r"[^а-я a-z]", "", value)
    value = value.replace("і", "и")
    value = value.replace("ї", "и")
    value = value.replace("ѣ", "е")
    value = re.sub(r"ъ(?=[^а-яё]|$)", "", value)

    return re.sub(r"\s+", " ", value).strip()


def normalize_text(value: str) -> str:
    """Схлопнуть пробелы и обрезать — для сравнения формулировок."""

    return re.sub(r"\s+", " ", str(value or "")).strip()


__all__ = ["normalize_name", "normalize_text"]
