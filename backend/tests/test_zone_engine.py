"""P0: единый интерфейс зоны и мягкое пересечение (TZ_ZONE_CHANNELS §2)."""

from __future__ import annotations

import math

import pytest

from app.core.engine import engine
from app.core.zone.resolver import (
    build_zones,
    resolve,
    snapshot,
    zone_ll,
)
from app.core.zone.schema import normalize_zone, zone_from_evidence


def _band(lat_min, lat_max, lon_min, lon_max, **extra):
    return normalize_zone({
        "kind": "band",
        "geometry": {
            "lat_min": lat_min,
            "lat_max": lat_max,
            "lon_min": lon_min,
            "lon_max": lon_max,
        },
        "source_table": extra.pop("source_table", "test:band"),
        **extra,
    })


def _polygon(lon_min, lat_min, lon_max, lat_max, **extra):
    return normalize_zone({
        "kind": "polygon",
        "geometry": {
            "type": "Polygon",
            "coordinates": [[
                [lon_min, lat_min],
                [lon_max, lat_min],
                [lon_max, lat_max],
                [lon_min, lat_max],
                [lon_min, lat_min],
            ]],
        },
        "source_table": extra.pop("source_table", "test:polygon"),
        **extra,
    })


CONTEXT = {
    "region": [54.0, 58.0, 30.0, 40.0],
    "bbox": [54.0, 58.0, 30.0, 40.0],
    "region_explicit": True,
    "time_window": ["2026-05-01", "2026-05-20"],
    "year": 2026,
    "duration": 0.0,
    "countries": [],
}


def test_curve_and_polygon_intersection_area_is_small():
    """Фено-полоса ∩ полигон ареала даёт область, а не полосу."""

    band = _band(
        54.0, 58.0, 30.0, 40.0,
        time_window=["2026-05-01", "2026-05-20"],
    )
    polygon = _polygon(32.0, 55.0, 34.0, 56.0)

    state = resolve([band, polygon], CONTEXT)

    assert state["narrowed"] is True
    assert state["area_km2"] is not None
    assert 5_000 < state["area_km2"] < 30_000
    assert state["geometry"] is not None
    assert state["bbox"] is not None


def test_incompatible_zones_give_rejection_not_empty_area():
    """Несовместные зоны → строка отбраковки, а не пустая область."""

    north = _band(60.0, 62.0, 30.0, 40.0)
    south = _band(54.0, 56.0, 30.0, 40.0)

    state = resolve([north, south], CONTEXT)

    assert state["area_km2"] is None
    assert state["narrowed"] is False
    assert state["conflict"] is True
    assert any(
        item["kind"] == "zone_conflict"
        for item in state["rejected"]
    )


def test_zone_ll_is_soft_and_distance_decays():
    """LR зоны положителен внутри и падает с расстоянием."""

    state = resolve([_band(54.0, 58.0, 30.0, 40.0)], CONTEXT)

    near, near_info = zone_ll([55.0, 56.0, 32.0, 34.0], state, CONTEXT)
    far, far_info = zone_ll([70.0, 71.0, 32.0, 34.0], state, CONTEXT)

    assert near > 0
    assert far < 0
    assert near > far
    assert near_info["overlap"] > 0
    assert far_info["overlap"] == 0
    assert far_info["distance_km"] > near_info["distance_km"]


def test_gps_point_is_hard_and_intersects_band():
    """GPS-точка — жёсткая зона; полоса вокруг неё даёт малую площадь."""

    gps = zone_from_evidence({
        "type": "coordinates",
        "details": {
            "latitude": 56.0,
            "longitude": 35.0,
            "validation": "confirmed",
        },
    }, CONTEXT)

    assert gps is not None
    assert gps["kind"] == "point"
    assert gps["hard"] is True

    state = resolve([gps, _band(54.0, 58.0, 30.0, 40.0)], CONTEXT)

    assert state["narrowed"] is True
    assert state["area_km2"] is not None
    assert state["area_km2"] < 1_000


def test_build_zones_skips_prior_region():
    """Априорная полоса не считается зоной: она ничего не сужает."""

    inside = {
        "type": "phenology",
        "implies": {
            "region": [55.0, 57.0],
            "time": ["2026-05-01", "2026-05-20"],
        },
        "details": {"phase": "full_leaf"},
    }
    prior = {
        "type": "phenology",
        "implies": {"region": [54.0, 58.0]},
        "details": {"phase": "full_leaf"},
    }

    assert len(build_zones([inside], CONTEXT)) == 1
    assert build_zones([prior], CONTEXT) == []


def test_engine_evaluate_exposes_zone_snapshot():
    """Движок отдаёт снимок зон рядом с funnel."""

    evidence = [{
        "type": "phenology",
        "kind": "phenology",
        "text": "Фенология: полная листва",
        "confidence": 0.5,
        "implies": {
            "region": [55.0, 57.0],
            "time": ["2026-05-01", "2026-05-20"],
        },
        "details": {"phase": "full_leaf", "leaf_pct": 80},
    }]

    result = engine.evaluate(evidence, dict(CONTEXT))
    zone = result.get("zone") or {}

    assert "zone" in result
    assert zone.get("zone_active", 0) >= 1
    assert zone.get("zone_area_km2") is not None
    assert "zone_area_km2" in result["funnel"]


def test_score_without_zone_state_is_unchanged():
    """Прямой вызов score() без зон сохраняет прежнее поведение."""

    result = engine.score({"region": [54.0, 58.0]}, [])

    assert result["zone"] is None
    assert result["ll"] == pytest.approx(math.log(0.1), abs=0.001)


def test_snapshot_is_json_safe():
    state = resolve([_band(55.0, 57.0, 32.0, 34.0)], CONTEXT)
    data = snapshot(state)

    assert "_shape" not in data
    assert data["zone_active"] == 1
    assert data["zone_narrowed"] is True


# ─────────────────── P0-доп: время в зонах ───────────────────


def test_incompatible_time_windows_give_zone_conflict():
    """Зоны с непересекающимися окнами дат → строка отбраковки."""

    spring = _band(
        55.0, 57.0, 32.0, 34.0,
        time_window=["2026-04-01", "2026-04-20"],
    )
    autumn = _band(
        55.0, 57.0, 32.0, 34.0,
        time_window=["2026-09-01", "2026-09-20"],
    )

    state = resolve([spring, autumn], CONTEXT)

    assert state["conflict"] is True
    assert any(
        "временные окна" in item["message"]
        for item in state["rejected"]
    )


def test_time_window_intersection_in_snapshot():
    """Пересечение окон зон попадает в снимок воронки."""

    a = _band(
        55.0, 57.0, 32.0, 34.0,
        time_window=["2026-05-01", "2026-05-20"],
    )
    b = _band(
        55.0, 57.0, 32.0, 34.0,
        time_window=["2026-05-10", "2026-06-01"],
    )

    state = resolve([a, b], CONTEXT)
    data = snapshot(state)

    assert data["zone_time_window"] == ["2026-05-10", "2026-05-20"]


def test_zone_ll_time_component_penalizes_outside_window():
    """Дата гипотезы вне окна зон — отрицательный временный вклад."""

    state = resolve([_band(
        54.0, 58.0, 30.0, 40.0,
        time_window=["2026-05-01", "2026-05-20"],
    )], CONTEXT)

    inside, inside_info = zone_ll(
        [55.0, 56.0, 32.0, 34.0],
        state,
        CONTEXT,
        hypo_time=["2026-05-05", "2026-05-15"],
    )
    outside, outside_info = zone_ll(
        [55.0, 56.0, 32.0, 34.0],
        state,
        CONTEXT,
        hypo_time=["2026-08-01", "2026-08-10"],
    )

    assert inside > 0
    assert inside_info["time_overlap"] > 0
    assert outside < inside
    assert outside_info["time_overlap"] == 0


def test_curve_zone_without_space_still_narrows_time():
    """Кривая без пространства сужает время, а не даёт пустоту."""

    curve = normalize_zone({
        "kind": "curve",
        "geometry": {"family": "solar", "params": {"x": 1}},
        "time_window": ["2026-05-01", "2026-05-20"],
        "confidence": 0.6,
        "source_table": "solar:shadow",
    })

    assert curve is not None
    state = resolve([curve], CONTEXT)

    assert state["area_km2"] is None
    assert state["time_window"] == ["2026-05-01", "2026-05-20"]
    assert state["narrowed"] is True
    assert state["conflict"] is False
