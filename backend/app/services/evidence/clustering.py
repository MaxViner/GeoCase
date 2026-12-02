"""Мост для старых импортов: логика живёт в ``app.core.evidence``."""

from app.core.evidence.clustering import (
    CLUSTER_WINDOW,
    GLOBAL_CLUSTER,
    assign_clusters,
    is_global,
)

__all__ = [
    "CLUSTER_WINDOW",
    "GLOBAL_CLUSTER",
    "assign_clusters",
    "is_global",
]
