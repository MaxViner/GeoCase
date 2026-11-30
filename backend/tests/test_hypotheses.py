"""Тир 0: контракт улик, движок гипотез и рендер «Выводов»."""

from __future__ import annotations

from app.services.evidence.contract import (
    build_context,
    enrich_evidence,
)
from app.services.geoInspectService.geo import summarize
from backend.app.services.reportingService.hypotheses import engine
from backend.app.services.reportingService.conclusions import conclusions


def _km_post(cluster_id="c3", start=0.0, end=0.0):
    return {
        "kind": "km_post",
        "type": "km_post",
        "cluster_id": cluster_id,
        "label": "Км-столб",
        "text": "М10 48",
        "observed": "столб М10, 48 км",
        "confidence": 0.8,
        "weight": 0.8,
        "orthogonal_group": "infra",
        "implies": {
            "road_ref": "М10",
            "km": 48,
        },
        "start": start,
        "end": end,
    }


def _phenology(cluster_id="c3", start=0.0, end=0.0):
    return {
        "kind": "phenology",
        "type": "phenology",
        "cluster_id": cluster_id,
        "label": "Фенология",
        "text": "листва берёз ~30%",
        "observed": "листва берёз ~30%, черёмуха в бутонах",
        "confidence": 0.7,
        "weight": 0.7,
        "orthogonal_group": "season",
        "implies": {
            "phase": "листва",
            "leaf_pct": 30,
            "region": {"lat_min": 56.4, "lat_max": 58.6},
            "time": ["2026-05-03", "2026-05-09"],
        },
        "start": start,
        "end": end,
    }


def test_contract_adds_implies_and_next_check():
    evidence = enrich_evidence([_km_post(cluster_id="c1")], 60.0, {})

    item = evidence[0]

    assert item["type"] == "km_post"
    assert item["cluster_id"] == "c1"
    assert item["implies"]["road_ref"] == "М10"
    assert item["orthogonal_group"] == "infra"
    assert item["next_check"]


def test_contract_keeps_evidence_without_implies():
    evidence = enrich_evidence(
        [{
            "kind": "sound_event",
            "label": "Звук",
            "text": "неопознанный крик",
            "confidence": 0.3,
            "details": {"sound_kind": "крик"},
        }],
        10.0,
        {},
    )

    assert len(evidence) == 1
    assert evidence[0]["implies"]
    assert evidence[0]["next_check"]


def test_engine_builds_hypothesis_with_support_and_check():
    result = engine.run(
        [_km_post(), _phenology()],
        build_context({"region": [56.0, 58.6]}, 60.0),
    )
    hypotheses = result["hypotheses"]

    assert hypotheses
    assert result["no_data_rationale"] is None

    km = next(
        item for item in hypotheses
        if item["rule_id"] == "R1"
    )

    assert km["support"]
    assert km["missing"]
    assert km["next_check"]
    assert 0.0 < km["confidence"] < 1.0
    assert any("km_post" in line for line in km["support"])


def test_foreign_cluster_does_not_support_hypothesis():
    bird = {
        "type": "bird",
        "cluster_id": "c1",
        "observed": "деркач",
        "weight": 0.9,
        "orthogonal_group": "season",
        "implies": {
            "species": "Crex crex",
            "region": [54.0, 60.0],
            "time": ["2026-05-01", "2026-06-01"],
        },
    }

    result = engine.run(
        [bird, _km_post(cluster_id="c3")],
        build_context({"region": [56.0, 58.6]}, 60.0),
    )

    km = next(
        item for item in result["hypotheses"]
        if item["cluster_id"] == "c3"
    )

    assert all("деркач" not in line for line in km["support"])
    assert any(item["cluster_id"] == "c1" for item in result["hypotheses"])


def test_evidence_without_implies_is_neutral():
    neutral = {
        "type": "bird",
        "cluster_id": "c3",
        "observed": "неопознанный крик",
        "weight": 0.9,
        "orthogonal_group": "season",
        "implies": {},
    }

    result = engine.run(
        [neutral, _km_post(cluster_id="c3")],
        build_context({"region": [56.0, 58.6]}, 60.0),
    )

    km = next(
        item for item in result["hypotheses"]
        if item["rule_id"] == "R1"
    )

    assert all("неопознанный" not in line for line in km["support"])
    assert all("неопознанный" not in line for line in km["contradict"])


def test_empty_evidence_builds_prior_hypotheses():
    result = engine.run([], build_context({}, 0.0))
    hypotheses = result["hypotheses"]

    assert len(hypotheses) == 3
    assert result["no_data_rationale"]
    assert all(item["id"] for item in hypotheses)
    assert all(item["next_check"] for item in hypotheses)
    assert all(item["region"] for item in hypotheses)
    assert all(
        "неизвест" not in item["statement"].casefold()
        for item in hypotheses
    )


def test_every_cluster_yields_hypothesis():
    evidence = [
        {
            "type": "custom_a",
            "cluster_id": "c1",
            "observed": "улика A",
            "weight": 0.4,
            "implies": {"region": [56.0, 57.0]},
        },
        {
            "type": "custom_b",
            "cluster_id": "c2",
            "observed": "улика B",
            "weight": 0.4,
            "implies": {"region": [57.0, 58.0]},
        },
    ]

    result = engine.run(evidence, build_context({}, 0.0))
    clusters = {
        item["cluster_id"] for item in result["hypotheses"]
    }

    assert {"c1", "c2"} <= clusters


def test_report_renders_informative_conclusions():
    result = engine.run(
        [_km_post(), _phenology()],
        build_context({"region": [56.0, 58.6]}, 60.0),
    )
    text = conclusions.render(result)

    assert "Выводы" in text
    assert "Подтверждает" in text
    assert "Проверка" in text
    assert "не " + "подтвержда" not in text.casefold()
    assert "не является " + "адресом" not in text.casefold()


def test_summarize_without_evidence_builds_priors():
    dossier = summarize([], {}, 0.0)

    assert len(dossier["hypotheses"]) == 3
    assert dossier["no_data_rationale"]
    assert all(
        item["next_check"] for item in dossier["hypotheses"]
    )


def test_summarize_returns_hypotheses_without_limitations():
    dossier = summarize(
        [_km_post(), _phenology()],
        {
            "created_at": "2026-05-05",
            "region": [56.0, 58.6],
        },
        60.0,
    )

    assert dossier["hypotheses"]
    assert "limitations" not in dossier
    assert "Выводы" in dossier["summary"]
    assert all(
        {"support", "missing", "next_check"} <= set(item)
        for item in dossier["hypotheses"]
    )
