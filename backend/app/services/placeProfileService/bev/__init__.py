"""Топологическая BEV-проекция.

Пакет строит карту сверху по относительной траектории и детекциям и
рендерит её в PNG. Метрика условная: цель v1 — показать порядок
движения и объекты рядом с маршрутом.
"""

from app.services.placeProfileService.bev.bev import build_bev_artifact
from app.services.placeProfileService.bev.projection import build_bev
from app.services.placeProfileService.bev.render import render_bev_png


__all__ = ["build_bev", "build_bev_artifact", "render_bev_png"]
