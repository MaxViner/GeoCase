"""Тир 0: контракт улик, движок гипотез и рендер «Выводов»."""

from __future__ import annotations

import pytest

from app.core.engine.conclusions.evidence.contract import (
    build_context,
    enrich_evidence,
)
from app.services.geoInspectorService.geo import summarize
from app.core.engine import engine
from app.core.engine.conclusions import conclusions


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
    assert not km["missing"]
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
    # Канальная характеристика (птица) не порождает свою гипотезу.
    assert not any(
        item["cluster_id"] == "c1"
        for item in result["hypotheses"]
    )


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

    assert len(hypotheses) == 6
    assert result["no_data_rationale"]
    assert all(item["id"] for item in hypotheses)
    assert all(item["next_check"] for item in hypotheses)
    assert all(item["region"] for item in hypotheses)
    assert all(
        item["bbox"].get("lon_min") is not None
        for item in hypotheses
    )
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

    assert len(dossier["hypotheses"]) == 6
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


# ─────────── ТЗ 2.1.4: канальные правила порождают гипотезы ───────────


def _phenology_narrow():
    """Фенология с узкой полосой внутри априора."""
    return {
        "type": "phenology",
        "cluster_id": "global",
        "observed": "листва ~80%,Active лето",
        "weight": 0.7,
        "orthogonal_group": "season",
        "implies": {
            "phase": "летняя вегетация",
            "leaf_pct": 80,
            "region": [56.0, 57.2],
            "time": ["2026-06-01", "2026-08-31"],
        },
    }


def test_phenology_with_narrow_band_becomes_hypothesis():
    """ТЗ 2.1.4: видео без GPS/топонимов/км-столбов получает сужение по фенологии."""
    result = engine.run(
        [_phenology_narrow()],
        build_context({"region": [56.0, 58.6]}, 60.0),
    )

    assert result["no_data_rationale"] is None
    assert len(result["hypotheses"]) == 1
    assert result["hypotheses"][0]["rule_id"] == "R3"
    assert result["hypotheses"][0]["narrowed"] is True
    assert result["band"]["narrowed"] is True


def test_phenology_wide_band_does_not_become_hypothesis():
    """ТЗ 2.3.2: широкая «канал-улика» (совпадает с априором) — не гипотеза."""
    # Полоса шире априора — не сужает, остаётся аргументом внутри R1
    wide = {
        "type": "phenology",
        "cluster_id": "global",
        "observed": "листва берёз ~30%",
        "weight": 0.7,
        "orthogonal_group": "season",
        "implies": {
            "phase": "листва",
            "leaf_pct": 30,
            "region": [50.0, 70.0],
            "time": ["2026-05-03", "2026-05-09"],
        },
    }

    result = engine.run(
        [wide, _km_post(cluster_id="c3")],
        build_context({"region": [56.0, 58.6]}, 60.0),
    )
    rule_ids = {item["rule_id"] for item in result["hypotheses"]}

    assert "R3" not in rule_ids
    assert "R1" in rule_ids


def test_bird_range_narrows_prior_as_hypothesis():
    """ТЗ 2.1.4: узкий ареал птицы сужает полосу и даёт гипотезу R4."""
    bird = {
        "type": "bird",
        "cluster_id": "global",
        "observed": "деркач (Crex crex)",
        "weight": 0.8,
        "orthogonal_group": "season",
        "implies": {
            "species": "Crex crex",
            "region": [56.0, 56.9],
            "time": ["2026-05-01", "2026-07-31"],
        },
    }

    result = engine.run([bird], build_context({"region": [56.0, 58.6]}, 0.0))
    rule_ids = {item["rule_id"] for item in result["hypotheses"]}

    assert "R4" in rule_ids
    assert result["band"]["narrowed"] is True


# ─────────── ТЗ 2.1.3: подтверждённые координаты у R2 ───────────


def test_confirmed_place_name_gets_coordinates():
    """ТЗ 2.1.3: location.py пишет details.lat/lon — движок читает их в points."""
    place = {
        "type": "place_name",
        "cluster_id": "c1",
        "observed": "Тверь",
        "weight": 0.8,
        "orthogonal_group": "toponym",
        "implies": {"text": "Тверь"},
        "details": {
            "validation": "confirmed",
            "latitude": 56.8587,
            "longitude": 35.9176,
        },
    }

    result = engine.run(
        [place],
        build_context({"region": [56.0, 58.6]}, 0.0),
    )
    hyp = result["hypotheses"][0]

    assert hyp["rule_id"] == "R2"
    points = hyp["geometry"]["points"]
    assert points
    assert points[0]["lat"] == pytest.approx(56.8587)
    assert points[0]["lon"] == pytest.approx(35.9176)
    assert "56.85870, 35.91760" in hyp["statement"]


def test_unconfirmed_place_name_has_no_points():
    """Без validation=confirmed координат в геометрии нет."""
    place = {
        "type": "place_name",
        "cluster_id": "c1",
        "observed": "Заборовье",
        "weight": 0.6,
        "orthogonal_group": "toponym",
        "implies": {"text": "Заборовье"},
        "details": {"validation": "unverified"},
    }

    result = engine.run(
        [place],
        build_context({"region": [56.0, 58.6]}, 0.0),
    )
    hyp = result["hypotheses"][0]

    assert hyp["rule_id"] == "R2"
    assert hyp["geometry"]["points"] == []
    assert "справочником" not in hyp["statement"]
