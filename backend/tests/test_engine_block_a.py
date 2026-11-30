"""P1-2 (блок А): численное ядро движка гипотез."""

from __future__ import annotations

import math

import pytest

from app.config import CONFLICT_NEGATIVE_FACTOR
from app.services.evidence.clustering import GLOBAL_CLUSTER
from app.services.reportingService.hypotheses import engine


def _evidence(
    region=None,
    *,
    type_name="phenology",
    group="season",
    weight=1.0,
) -> dict:
    implies = {"region": region} if region is not None else {}

    return {
        "type": type_name,
        "cluster_id": GLOBAL_CLUSTER,
        "observed": type_name,
        "implies": implies,
        "weight": weight,
        "orthogonal_group": group,
    }


def _hypothesis(region) -> dict:
    return {
        "prior_odds": 1.0,
        "cluster_id": GLOBAL_CLUSTER,
        "region": region,
        "time": None,
    }


def test_a1_narrow_evidence_contributes_more_than_wide():
    hypothesis = _hypothesis([56.0, 59.0])
    narrow = engine.score(
        hypothesis,
        [_evidence([56.5, 56.6])],
    )
    wide = engine.score(
        hypothesis,
        [_evidence([50.0, 70.0])],
    )

    assert narrow["ll"] > wide["ll"]
    assert narrow["contributions"][0]["llr"] > wide["contributions"][0]["llr"]


def test_a1_negative_is_not_scaled_by_width():
    hypothesis = _hypothesis([56.0, 59.0])
    narrow = engine.score(
        hypothesis,
        [_evidence([70.0, 70.1])],
    )
    wide = engine.score(
        hypothesis,
        [_evidence([60.0, 90.0])],
    )

    assert narrow["ll"] == wide["ll"]


def test_a2_km_post_match_supports_own_band_and_sinks_foreign():
    evidence = _evidence(
        [56.0, 56.1],
        type_name="km_post_match",
        group="infra",
        weight=0.8,
    )
    own = engine.score(_hypothesis([56.0, 56.2]), [evidence])
    foreign = engine.score(_hypothesis([58.0, 58.2]), [evidence])

    assert own["ll"] > foreign["ll"]
    assert foreign["contradict"]


def test_a2_plain_km_post_without_region_is_neutral():
    evidence = {
        "type": "km_post",
        "cluster_id": GLOBAL_CLUSTER,
        "observed": "М10, 48 км",
        "implies": {"road_ref": "М10", "km": 48},
        "weight": 0.8,
        "orthogonal_group": "infra",
    }
    result = engine.score(_hypothesis([56.0, 59.0]), [evidence])

    assert result["ll"] == pytest.approx(0.0)
    assert result["contributions"] == []


def test_a3_intra_group_conflict_is_recorded_and_weakens_negative():
    positive = _evidence([56.0, 57.0], type_name="phenology")
    negative = _evidence(
        [70.0, 71.0],
        type_name="bird",
    )
    hypothesis = _hypothesis([56.0, 59.0])

    negative_only = engine.score(hypothesis, [negative])
    both = engine.score(hypothesis, [positive, negative])

    assert both["conflicts"]
    assert both["conflicts"][0]["group"] == "season"

    conflict_llr = next(
        item["llr"]
        for item in both["contributions"]
        if item.get("conflict")
    )
    expected = (
        negative_only["contributions"][0]["llr"]
        * CONFLICT_NEGATIVE_FACTOR
    )

    assert conflict_llr == pytest.approx(expected, abs=0.01)


def test_a4_confidence_is_labelled_honestly():
    result = engine.run(
        [{
            "type": "place_name",
            "cluster_id": "c1",
            "text": "Сосновка",
            "implies": {"text": "Сосновка"},
            "weight": 0.5,
            "orthogonal_group": "toponym",
        }],
        {"region": [56.0, 59.0], "time_window": None},
    )

    assert result["confidence_label"] == "оценка уверенности движка"
    assert result["hypotheses"][0]["confidence_kind"] == "softmax_top5"


def test_a4_top5_is_softmax_and_rest_is_sigmoid():
    items = [
        {"ll": float(value)}
        for value in (5, 3, 2, 1, 0, -2)
    ]

    engine._apply_softmax(items)

    top = items[:5]

    assert sum(item["confidence"] for item in top) == pytest.approx(
        1.0,
        abs=0.02,
    )
    assert all(
        item["confidence_kind"] == "softmax_top5"
        for item in top
    )
    assert items[5]["confidence_kind"] == "sigmoid"
    assert items[5]["confidence"] == pytest.approx(
        1.0 / (1.0 + math.exp(2.0)),
        abs=0.001,
    )


def test_a5_select_is_capped_and_keeps_each_cluster():
    scored = [
        {"cluster_id": "c1", "ll": float(value)}
        for value in (10, 9, 8, 7, 6, 5)
    ] + [
        {"cluster_id": "c2", "ll": 1.0},
    ]

    selected = engine._select(scored, 10)

    assert len(selected) <= engine.MAX_HYPOTHESES
    assert engine.MAX_HYPOTHESES <= 6
    assert {item["cluster_id"] for item in selected} == {"c1", "c2"}


def test_engine_never_returns_empty_without_evidence():
    result = engine.run([], {"region": [56.0, 59.0]})

    assert result["hypotheses"]
    assert result["no_data_rationale"]
