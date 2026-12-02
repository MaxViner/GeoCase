"""Мост для старых импортов: логика живёт в ``app.core.evidence``.

Контракт улики и фабрики перенесены в core-слой (ТЗ, Часть 0). Модуль
сохранён только чтобы не рвать существующие импорты
``app.services.evidence.contract``; вся реализация — в core.
"""

from app.core.evidence.contract import (
    DEFAULT_REGION,
    ORTHOGONAL_GROUP,
    TYPE_MAP,
    build_context,
    enrich_evidence,
    ensure_contract,
    to_evidence,
)

__all__ = [
    "DEFAULT_REGION",
    "ORTHOGONAL_GROUP",
    "TYPE_MAP",
    "build_context",
    "enrich_evidence",
    "ensure_contract",
    "to_evidence",
]
