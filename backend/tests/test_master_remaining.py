"""ТЗ MASTER: bbox, резолвер, страна, отзывы и ранний выход."""

from __future__ import annotations

import pytest

from app.core.early_exit import decide
from app.core.engine import engine
from app.core.engine import resolver


def _place(text="Тверь", *, lat=None, lon=None, validation="unverified"):
    details = {"validation": validation}

    if lat is not None:
        details["latitude"] = lat
        details["longitude"] = lon

    return {
        "type": "place_name",
        "kind": "place_mention",
        "cluster_id": "c1",
        "observed": text,
        "weight": 0.7,
        "orthogonal_group": "toponym",
        "implies": {"text": text},
        "details": details,
    }


# ─────────────────── 2.1.1: bbox и обратная совместимость ───────────────────


def test_region_accepts_legacy_band_dict_and_four_numbers():
    assert engine._region([56.0, 58.6]) == [56.0, 58.6]
    assert engine._region([58.6, 56.0]) == [56.0, 58.6]
    assert engine._region({
        "lat_min": 56.0,
        "lat_max": 58.6,
        "lon_min": 30.0,
        "lon_max": 40.0,
    }) == [56.0, 58.6]
    assert engine._region([56.0, 58.6, 30.0, 40.0]) == [56.0, 58.6]


def test_overlap_uses_longitude_when_bbox_has_it():
    left = {"lat_min": 56, "lat_max": 57, "lon_min": 30, "lon_max": 35}
    right = {"lat_min": 56, "lat_max": 57, "lon_min": 40, "lon_max": 45}

    assert engine._overlap(left, right) is None

    near = {"lat_min": 56.5, "lat_max": 57.5, "lon_min": 34, "lon_max": 36}
    hit = engine._overlap(left, near)

    assert hit
    assert hit["lon_min"] == 34.0
    assert hit["lon_max"] == 35.0


def test_narrow_bbox_contributes_more_than_large_bbox():
    hypothesis = {
        "prior_odds": 1.0,
        "cluster_id": "c1",
        "bbox": {"lat_min": 56, "lat_max": 57, "lon_min": 30, "lon_max": 40},
        "region": [56, 57],
        "time": None,
    }
    narrow = {
        "type": "phenology",
        "cluster_id": "c1",
        "observed": "узкая полоса",
        "weight": 1.0,
        "implies": {
            "region": {"lat_min": 56.2, "lat_max": 56.4, "lon_min": 32, "lon_max": 33},
        },
    }
    wide = {
        "type": "phenology",
        "cluster_id": "c1",
        "observed": "широкая полоса",
        "weight": 1.0,
        "implies": {
            "region": {"lat_min": 50, "lat_max": 60, "lon_min": 25, "lon_max": 50},
        },
    }

    assert engine.score(hypothesis, [narrow])["ll"] > engine.score(
        hypothesis, [wide],
    )["ll"]


def test_fallback_priors_preserve_longitude_bbox():
    priors = engine.fallback_priors({
        "region": {"lat_min": 40.5, "lat_max": 55.5, "lon_min": 46.5, "lon_max": 87.5},
    })

    assert len(priors) == 9
    assert all(46.5 <= item["bbox"]["lon_min"] <= 87.5 for item in priors)
    assert all(46.5 <= item["bbox"]["lon_max"] <= 87.5 for item in priors)
    assert len({item["bbox"]["lon_min"] for item in priors}) == 3
    assert len({item["bbox"]["lat_min"] for item in priors}) == 3


# ─────────────────── 2.2.1: страна заменяет DEFAULT_REGION ───────────────────


def test_country_context_replaces_default_region():
    result = engine.run([], {
        "region": [56.0, 58.6],
        "region_explicit": False,
        "countries": [{"code": "KZ", "score": 0.9}],
    })

    assert result["hypotheses"]
    assert all(
        40.5 <= item["region"][0] <= 55.5
        and 40.5 <= item["region"][1] <= 55.5
        for item in result["hypotheses"]
    )


def test_explicit_region_wins_over_country():
    result = engine.run([], {
        "region": [56.0, 58.6],
        "region_explicit": True,
        "countries": [{"code": "KZ", "score": 0.9}],
    })

    assert all(
        item["region"][0] >= 55.9
        for item in result["hypotheses"]
    )


# ─────────────────── 2.1.2: резолвер гипотез ───────────────────


def test_resolver_returns_gps_point_as_candidate():
    hypothesis = {
        "rule_id": "R6",
        "statement": "GPS",
        "geometry": {
            "region": [56.85, 56.95],
            "bbox": {"lat_min": 56.85, "lat_max": 56.95, "lon_min": 35.9, "lon_max": 36.0},
            "points": [{"lat": 56.8587, "lon": 35.9176, "source": "coordinates"}],
        },
    }

    candidates = resolver.resolve(hypothesis)

    assert candidates
    assert candidates[0]["lat"] == pytest.approx(56.8587)
    assert candidates[0]["lon"] == pytest.approx(35.9176)
    assert "yandex.ru/maps" in candidates[0]["url"]


def test_resolver_uses_confirmed_place_coordinates():
    hypothesis = {
        "rule_id": "R2",
        "statement": "Топоним",
        "geometry": {"region": [56.0, 59.0], "points": []},
        "details": {
            "validation": "confirmed",
            "latitude": 56.8587,
            "longitude": 35.9176,
        },
        "implies": {"text": "Тверь"},
    }

    candidates = resolver.resolve(hypothesis)

    assert len(candidates) == 1
    assert candidates[0]["source"] == "place_name"
    assert candidates[0]["score"] >= 0.9


def test_resolver_places_in_band_from_local_osm():
    hypothesis = {
        "rule_id": "R3",
        "statement": "Фенология",
        "geometry": {
            "region": [56.0, 57.0],
            "bbox": {"lat_min": 56.0, "lat_max": 57.0, "lon_min": 34.0, "lon_max": 36.0},
            "points": [],
        },
    }
    places = [
        {"lat": 56.5, "lon": 35.0, "tags": {"place": "village", "name": "Тестовка"}},
        {"lat": 60.0, "lon": 35.0, "tags": {"place": "town", "name": "Вне полосы"}},
    ]

    candidates = resolver.resolve(hypothesis, {"places": places})

    assert [item["label"] for item in candidates] == ["Тестовка (village)"]
    assert candidates[0]["source"] == "osm_places"


def test_annotate_makes_next_check_a_concrete_map_url():
    hypothesis = {
        "rule_id": "R2",
        "statement": "Топоним",
        "geometry": {"region": [56.0, 59.0], "points": []},
        "next_check": "найти топоним на карте",
    }

    resolver.annotate([hypothesis])

    assert "https://yandex.ru/maps" in hypothesis["next_check"]
    assert hypothesis["map_query"]["url"].startswith("https://")


# ─────────────────── 2.2.3: отзывы о гипотезах ───────────────────


def test_review_multiplier_confirms_and_rejects():
    evidence = [_place(text="Тверь")]

    base = engine.run(evidence, {"region": [56.0, 59.0]})
    confirmed = engine.run(evidence, {
        "region": [56.0, 59.0],
        "hypothesis_reviews": [{
            "rule_id": "R2",
            "cluster_id": "c1",
            "status": "confirmed",
        }],
    })
    rejected = engine.run(evidence, {
        "region": [56.0, 59.0],
        "hypothesis_reviews": [{
            "rule_id": "R2",
            "cluster_id": "c1",
            "status": "rejected",
        }],
    })

    assert confirmed["hypotheses"][0]["ll"] > base["hypotheses"][0]["ll"]
    assert rejected["hypotheses"][0]["ll"] < base["hypotheses"][0]["ll"]
    assert confirmed["hypotheses"][0]["review"]["status"] == "confirmed"


# ─────────────────── 1.2.2–1.2.5: ранний выход ───────────────────


def _gps_job(options=None):
    return {
        "options": options or {},
        "stages": {
            "prepare": {
                "status": "completed",
                "result": {"duration": 12.0},
            },
            "metadata": {
                "status": "completed",
                "result": {
                    "gps": [{"latitude": 56.8587, "longitude": 35.9176}],
                    "created_at": None,
                },
            },
        },
    }


def test_early_exit_closes_on_validated_gps():
    decision = decide(_gps_job())

    assert decision["closed"] is True
    assert decision["hard_evidence"] == "gps"
    assert "закрыта" in decision["reason"]


def test_early_exit_refuses_without_hard_evidence():
    job = {
        "options": {},
        "stages": {
            "prepare": {"status": "completed", "result": {"duration": 10.0}},
            "visual_analysis": {
                "status": "completed",
                "result": {"profile": {"season": "лето"}},
            },
        },
    }

    decision = decide(job)

    assert decision["closed"] is False
    assert decision["hard_evidence"] is None


def test_early_exit_disabled_restores_full_run():
    decision = decide(_gps_job({"funnel_early_exit": False}))

    assert decision["closed"] is False
    assert "полный прогон" in decision["reason"]


def test_early_exit_thresholds_come_from_options():
    decision = decide(_gps_job({
        "early_exit_max_area_km": 1,
    }))

    assert decision["closed"] is False
    assert "area" in decision["reason"]
