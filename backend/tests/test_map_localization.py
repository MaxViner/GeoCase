from __future__ import annotations

import json
import importlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.server import appServer
from app.core.pipeline import OPTIONAL, REQUIRES, STAGES
from app.services.mapLocalizationService.engine import localize
from app.services.mapLocalizationService.geo_utils import (
    area_km2,
    bbox_from_point,
    bbox_of,
    intersect,
    max_side_km,
    union,
)
from app.services.mapLocalizationService.geocode import geocode
from app.services.mapLocalizationService.inputs import collect_inputs
from app.services.mapLocalizationService.priors import build_priors
from app.services.mapLocalizationService.stage import extract_map_localization
from app.storage import StorageService


EMPTY_GEO = {
    "geocoded_places": [],
    "geocoded_region": None,
    "km_post_matches": [],
    "degradations": [],
}


@pytest.fixture()
def client():
    with TestClient(appServer) as test_client:
        yield test_client


def _values(**overrides) -> dict:
    values = {
        "gps_points": [],
        "place_queries": [],
        "region_query": None,
        "road_posts": [],
        "latitude_band": None,
        "date_window": None,
        "country": None,
        "landscape": [],
        "exclude_areas": [],
        "center": None,
        "max_radius_km": None,
        "use_network": False,
        "bands_detail": [],
    }
    values.update(overrides)

    return values


def _stages(**results) -> dict:
    stages = {}

    for name, result in results.items():
        stages[name] = {
            "status": "completed",
            "result": result,
        }

    return stages


# ─────────────────────── стадия в пайплайне ───────────────────────


def test_stage_is_before_map_area_and_depends_only_on_prepare():
    assert STAGES[-3:] == ("map_localization", "map_area", "geo_match")
    assert REQUIRES["map_localization"] == ("prepare",)
    assert "location_evidence" in OPTIONAL["map_localization"]


# ─────────────────────── гео-утилиты ───────────────────────


def test_bbox_of_normalizes_and_rejects_garbage():
    assert bbox_of([10, 20, 5, 15]) == [5.0, 15.0, 10.0, 20.0]
    assert bbox_of([56.0, 58.6]) == [-180.0, 56.0, 180.0, 58.6]
    assert bbox_of("not a bbox") is None
    assert bbox_of([1, 2, 3]) is None


def test_bbox_from_point_keeps_radius_and_intersections():
    box = bbox_from_point(56.0, 35.0, 10.0)

    assert box is not None
    assert 19.0 <= max_side_km(box) <= 21.0

    inner = bbox_from_point(56.0, 35.0, 2.0)
    outer = bbox_from_point(56.0, 35.0, 5.0)

    assert intersect(inner, outer) == inner
    assert union([inner, outer]) == outer
    assert area_km2(inner) < area_km2(outer)


# ─────────────────────── поля ввода ───────────────────────


def test_inputs_autofill_from_previous_stages():
    stages = _stages(
        metadata={"gps": [{"latitude": 56.85, "longitude": 35.9}]},
        visual_analysis={
            "km_post_clues": [{
                "details": {"road_ref": "Р-132", "km": 45},
                "confidence": 0.7,
                "start": 12.0,
            }],
        },
    )

    payload = collect_inputs(stages, None)

    assert payload["values"]["gps_points"][0]["lat"] == 56.85
    assert payload["values"]["road_posts"][0]["road_ref"] == "Р-132"
    assert payload["sources"]["gps_points"] == "auto"
    assert payload["sources"]["center"] == "empty"
    assert {item["id"] for item in payload["fields"]} >= {
        "gps_points",
        "place_queries",
        "region_query",
        "road_posts",
        "latitude_band",
        "center",
        "use_network",
    }


def test_user_overrides_beat_autofill():
    stages = _stages(
        metadata={"gps": [{"latitude": 56.85, "longitude": 35.9}]},
    )

    payload = collect_inputs(
        stages,
        None,
        overrides={
            "region_query": "Тверская область",
            "center": {"lat": 57.1, "lon": 34.8},
            "place_queries": ["Погост Ивановский"],
            "use_network": False,
        },
    )

    assert payload["sources"]["region_query"] == "user"
    assert payload["values"]["region_query"]["text"] == "Тверская область"
    assert payload["values"]["center"]["lat"] == 57.1
    assert payload["values"]["center"]["lon"] == 34.8
    assert payload["values"]["place_queries"][0]["text"] == "Погост Ивановский"
    assert payload["values"]["use_network"] is False


def test_post_text_is_parsed_into_road_and_km():
    payload = collect_inputs(
        {},
        None,
        overrides={"road_posts": ["Р-132, 45 км"]},
    )

    post = payload["values"]["road_posts"][0]

    assert post["road_ref"] == "Р-132"
    assert post["km"] == 45.0
    assert post["origin"] == "user"


# ─────────────────────── решение «точка или область» ───────────────────────


def test_gps_gives_point_with_radius():
    values = _values(gps_points=[{
        "lat": 56.85,
        "lon": 35.9,
        "radius_km": 0.15,
        "confidence": 0.95,
        "label": "GPS метаданных файла",
    }])

    result = localize(values, EMPTY_GEO, build_priors(values))

    assert result["resolution"] == "point"
    assert result["coordinates"]["lat"] == 56.85
    assert result["coordinates"]["radius_km"] == 0.15
    assert result["area"]["bbox"]
    assert result["external_links"]


def test_km_post_gives_point_on_road():
    values = _values(road_posts=[{
        "road_ref": "Р-132",
        "km": 45.0,
        "matched": True,
        "lat": 56.5,
        "lon": 34.7,
        "confidence": 0.8,
    }])

    result = localize(values, EMPTY_GEO, build_priors(values))

    assert result["resolution"] == "point"
    assert result["coordinates"]["group"] == "infra"


def test_unverified_toponym_gives_area_not_point():
    values = _values(place_queries=[{
        "text": "Ивановка",
        "kind": "place_mention",
        "lat": 56.5,
        "lon": 35.0,
        "precision": "village",
        "validation": "confirmed",
        "confidence": 0.7,
    }])

    result = localize(values, EMPTY_GEO, build_priors(values))

    assert result["resolution"] in ("narrow_area", "wide_area")
    assert result["coordinates"] is not None
    assert result["area"]["bbox"]


def test_empty_inputs_still_return_apriori_area():
    values = _values()

    result = localize(values, EMPTY_GEO, build_priors(values))

    assert result["resolution"] == "bands"
    assert result["area"]["bbox"]
    assert result["coordinates"] is not None
    assert result["summary"]

    layers = {
        feature["properties"]["layer"]
        for feature in result["geojson"]["features"]
    }

    assert {"frame", "area", "target"} <= layers


def test_max_radius_shrinks_area():
    values = _values(
        latitude_band=[56.0, 58.6],
        max_radius_km=50.0,
    )

    result = localize(values, EMPTY_GEO, build_priors(values))

    assert max_side_km(result["area"]["bbox"]) <= 101.0


def test_geojson_carries_candidate_and_target_layers():
    values = _values(
        gps_points=[{"lat": 56.85, "lon": 35.9, "radius_km": 0.15}],
        place_queries=[{
            "text": "Ивановка",
            "lat": 56.86,
            "lon": 35.91,
            "precision": "village",
            "validation": "confirmed",
            "confidence": 0.7,
        }],
    )

    result = localize(values, EMPTY_GEO, build_priors(values))
    layers = [item["properties"]["layer"] for item in result["geojson"]["features"]]

    assert "candidate" in layers
    assert "candidate_area" in layers
    assert layers.count("target") == 1


# ─────────────────────── деградация без сети ───────────────────────


def test_geocode_without_network_reports_degradation():
    result = geocode(_values(), use_network=False)

    assert result["geocoded_places"] == []
    assert result["km_post_matches"] == []
    assert result["degradations"]
    assert "отключён" in result["degradations"][0].lower()


def test_km_post_without_osm_point_is_not_matched(monkeypatch):
    module = importlib.import_module(
        "app.services.mapLocalizationService.geocode"
    )

    monkeypatch.setattr(
        module,
        "_search_overpass",
        lambda road_ref, result: module._empty_road(road_ref),
    )

    values = _values(road_posts=[{"road_ref": "Р-132", "km": 45.0}])
    result = module.geocode(values, use_network=True)

    assert result["km_post_matches"] == []


# ─────────────────────── стадия целиком ───────────────────────


def test_stage_writes_artifacts_and_result(tmp_path: Path):
    storage = StorageService(tmp_path, run_id="run-test")
    storage.ensure_dirs()

    stages = _stages(
        metadata={"gps": [{"latitude": 56.85, "longitude": 35.9}]},
    )

    result = extract_map_localization(
        storage,
        stages,
        {},
        overrides={"use_network": False},
    )

    assert result["resolution"] == "point"
    assert result["artifact"].startswith("runs/")
    assert result["geojson_artifact"].startswith("runs/")
    assert (storage.run_dir / "map_localization.json").is_file()
    assert (storage.run_dir / "map_localization.geojson").is_file()

    saved = json.loads(
        (storage.result_dir / "coordinates.json").read_text(encoding="utf-8")
    )

    assert saved["status"] == "point"
    assert saved["latitude"] == 56.85
    assert saved["artifact"].startswith("runs/")
    assert result["observations"]
    assert all(
        item["source"] == "map_localization"
        for item in result["observations"]
    )


def test_stage_never_returns_empty_result(tmp_path: Path):
    storage = StorageService(tmp_path, run_id="run-empty")
    storage.ensure_dirs()

    result = extract_map_localization(
        storage,
        {},
        {},
        overrides={"use_network": False},
    )

    assert result["resolution"] == "bands"
    assert result["area"]["bbox"]
    assert result["summary"]
    assert result["note"]
    assert not (storage.result_dir / "coordinates.json").exists()


# ─────────────────────── контракт API ───────────────────────


def test_map_search_unknown_job_returns_404(client):
    job_id = "0" * 32

    for method, path in (
        ("get", f"/api/jobs/{job_id}/map-search"),
        ("get", f"/api/jobs/{job_id}/map-search/inputs"),
        ("get", f"/api/jobs/{job_id}/map-search.geojson"),
        ("post", f"/api/jobs/{job_id}/map-search"),
        ("delete", f"/api/jobs/{job_id}/map-search/overrides"),
    ):
        response = (
            client.post(path, json={})
            if method == "post"
            else getattr(client, method)(path)
        )

        assert response.status_code == 404, (method, path)


def test_map_search_openapi_contract(client):
    schema = client.get("/openapi.json").json()
    paths = schema["paths"]

    assert "post" in paths["/api/jobs/{job_id}/map-search"]
    assert "get" in paths["/api/jobs/{job_id}/map-search"]
    assert "get" in paths["/api/jobs/{job_id}/map-search.geojson"]
    assert "delete" in paths["/api/jobs/{job_id}/map-search/overrides"]

    request_schema = schema["components"]["schemas"]["MapSearchRequest"]
    properties = request_schema["properties"]

    assert "place_queries" in properties
    assert "region_query" in properties
    assert "latitude_band" in properties
    assert "use_network" in properties
