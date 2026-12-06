"""Роутеры FastAPI."""


from app.api.endpoints.ai import router as ai_router
from app.api.endpoints.artifacts import router as artifact_router
from app.api.endpoints.geo_match import router as geo_match_router
from app.api.endpoints.geo_research import router as geo_research_router
from app.api.endpoints.ghost_map import router as ghost_map_router
from app.api.endpoints.health import router as health_router
from app.api.endpoints.jobs import router as job_router
from app.api.endpoints.koda_flow import router as koda_flow_router
from app.api.endpoints.location_prompt import (
    router as location_prompt_router,
)
from app.api.endpoints.map_search import router as map_search_router
from app.api.endpoints.observations import router as observation_router
from app.api.endpoints.options import router as option_router
from app.api.endpoints.reports import router as report_router
from app.api.endpoints.dev.odometry_lab import (
    router as odometry_lab_router,
)
from app.api.endpoints.dev.services import (
    router as dev_services_router,
)
from app.api.endpoints.dev.video_lab import router as video_lab_router

__all__ = [
    "ai_router",
    "artifact_router",
    "geo_match_router",
    "geo_research_router",
    "ghost_map_router",
    "health_router",
    "job_router",
    "koda_flow_router",
    "location_prompt_router",
    "map_search_router",
    "observation_router",
    "option_router",
    "report_router",
    "dev_services_router",
    "odometry_lab_router",
    "video_lab_router",
]