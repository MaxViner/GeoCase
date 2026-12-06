"""Модуль геометрической геолокализации по BEV-скетчу и OSM.

Публичный интерфейс пакета:
- Sketch, Polyline, LandPoly, PointMark — модель скетча;
- Camera, build_sketch, pitch_from_sky — проекция кадра на землю;
- match_sketch, rasterize_layers — сопоставление с картой;
- locate — консенсус по тайлам;
- fuse — объединение с текстовым каналом;
- extract_geo_match — стадия пайплайна.
"""

from app.services.geoMatchService.sketch import (
    LandPoly,
    PointMark,
    Polyline,
    Sketch,
)
from app.services.geoMatchService.projection import (
    Camera,
    build_sketch,
    ground_to_pixel,
    pitch_from_sky,
    pixel_to_ground,
    world_from_pixel,
)
from app.services.geoMatchService.matcher import (
    MapRaster,
    MatchResult,
    match_sketch,
    rasterize_layers,
    rasterize_sketch,
)
from app.services.geoMatchService.consensus import locate, preselect_tiles
from app.services.geoMatchService.fusion import fuse
from app.services.geoMatchService.render import (
    render_bev_mask_png,
    render_sketch_png,
)
from app.services.geoMatchService.stage import extract_geo_match


__all__ = [
    "Camera",
    "LandPoly",
    "MapRaster",
    "MatchResult",
    "PointMark",
    "Polyline",
    "Sketch",
    "build_sketch",
    "extract_geo_match",
    "fuse",
    "ground_to_pixel",
    "locate",
    "match_sketch",
    "pitch_from_sky",
    "pixel_to_ground",
    "preselect_tiles",
    "rasterize_layers",
    "rasterize_sketch",
    "render_bev_mask_png",
    "render_sketch_png",
    "world_from_pixel",
]
