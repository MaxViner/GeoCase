"""Общие утилиты: нормализация текста, матчинг, HTTP, TTL-кэш."""

from app.services.ghostMapService.common.matching import best_match, match_name
from app.services.ghostMapService.common.status import append_log, read_json, write_json
from app.services.ghostMapService.common.textnorm import normalize_name, normalize_text
from app.services.ghostMapService.common.ttl_cache import TTLCache

__all__ = [
    "TTLCache",
    "append_log",
    "best_match",
    "match_name",
    "normalize_name",
    "normalize_text",
    "read_json",
    "write_json",
]
