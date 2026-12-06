"""Контракт улики и кластеризация."""

from app.core.engine.conclusions.evidence.clustering import (
    CLUSTER_WINDOW,
    GLOBAL_CLUSTER,
    assign_clusters,
    is_global,
)
from app.core.engine.conclusions.evidence.contract import (
    DEFAULT_REGION,
    ORTHOGONAL_GROUP,
    TYPE_MAP,
    build_context,
    enrich_evidence,
    ensure_contract,
    to_evidence,
)

__all__ = [
    "CLUSTER_WINDOW",
    "DEFAULT_REGION",
    "GLOBAL_CLUSTER",
    "ORTHOGONAL_GROUP",
    "TYPE_MAP",
    "assign_clusters",
    "build_context",
    "enrich_evidence",
    "ensure_contract",
    "is_global",
    "to_evidence",
]
