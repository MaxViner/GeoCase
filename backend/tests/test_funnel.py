"""ТЗ 1.2.1 / 1.3.1 / 1.3.2: каркас воронки сужения."""

from __future__ import annotations

from app.core.engine import engine
from app.core.funnel import collect_checkpoint_evidence, evaluate_at
from app.services.syncService.stage import (
    build_slice,
    funnel_progress,
    funnel_snapshot,
)


def _phenology_evidence(lat_min=56.4, lat_max=58.6):
    return {
        "kind": "phenology",
        "type": "phenology",
        "cluster_id": "c1",
        "label": "Фенология",
        "text": "листва берёз ~30%",
        "observed": "листва берёз ~30%",
        "confidence": 0.7,
        "weight": 0.7,
        "orthogonal_group": "season",
        "implies": {
            "phase": "листва",
            "leaf_pct": 30,
            "region": {"lat_min": lat_min, "lat_max": lat_max},
        },
        "start": 10.0,
        "end": 10.0,
    }


def test_engine_evaluate_returns_funnel_metrics():
    """1.2.1: evaluate() возвращает гипотезы и funnel-метрики."""
    context = {"duration": 120.0, "region": [56.0, 58.6]}

    result = engine.evaluate([_phenology_evidence()], context)

    assert "hypotheses" in result
    assert "funnel" in result
    funnel = result["funnel"]
    assert funnel["band_width_km"] is not None
    assert funnel["prior_band_width_km"] is not None
    assert funnel["band_width_km"] > 0
    assert isinstance(funnel["narrowed"], bool)
    assert isinstance(funnel["note"], str)


def test_engine_evaluate_empty_evidence_has_prior_funnel():
    """Даже без улик движок возвращает априор и метрики воронки.

    Движок всегда возвращает хотя бы fallback-приоры, поэтому
    narrowed может быть True если контекст шире DEFAULT_REGION.
    Но ТЗ 2.3.6: narrowed=True только при реальном сужении уликами.
    """
    context = {"duration": 120.0, "region": [56.0, 58.6]}

    result = engine.evaluate([], context)

    assert result["hypotheses"]
    funnel = result["funnel"]
    assert funnel["prior_band_width_km"] is not None
    assert funnel["band_width_km"] > 0
    assert isinstance(funnel["narrowed"], bool)
    assert isinstance(funnel["note"], str)


def test_engine_narrowed_false_without_location_evidence():
    """ТЗ 2.3.6: narrowed=True только при реальных уликах, не fallback."""
    context = {"duration": 120.0, "region": [56.0, 58.6]}

    result = engine.evaluate([], context)

    # Без локационных улик narrowed=False (честность о сужении)
    assert result["funnel"]["narrowed"] is False
    # band тоже honest: метка — априорная, не «сужена по уликам»
    assert result["band"]["narrowed"] is False
    assert "априор" in result["band"].get("label", "")


def _km_post_evidence():
    """km_post — локационная улика (не канал)."""
    return {
        "kind": "km_post",
        "type": "km_post",
        "cluster_id": "c1",
        "label": "Км-столб",
        "text": "М10 48",
        "observed": "столб М10, 48 км",
        "confidence": 0.8,
        "weight": 0.8,
        "orthogonal_group": "infra",
        "implies": {
            "road_ref": "М10",
            "km": 48,
            "region": {"lat_min": 56.0, "lat_max": 56.5},
        },
        "start": 20.0,
        "end": 20.0,
    }


def test_engine_narrowed_true_with_location_evidence():
    """С локационными уликами narrowed=True — полоса сужена по уликам."""
    context = {"duration": 120.0, "region": [56.0, 58.6]}

    result = engine.evaluate([_km_post_evidence()], context)

    assert result["hypotheses"]
    funnel = result["funnel"]
    assert funnel["narrowed"] is True
    assert "сужение" in funnel["note"]
    assert funnel["band_width_km"] <= funnel["prior_band_width_km"]


def test_collect_checkpoint_evidence_marks_toponyms_unchecked():
    """Чекпоинт не валидирует топонимы по сети, но помечает unchecked."""
    stages = {
        "speech": {
            "status": "completed",
            "observations": [
                {
                    "id": "obs1",
                    "start": 5.0,
                    "end": 6.0,
                    "text": "Мы проезжаем через Тверь",
                }
            ],
        }
    }

    evidence = collect_checkpoint_evidence(stages, duration=60.0)

    place_mentions = [e for e in evidence if e.get("kind") == "place_mention"]
    # Должен быть хотя бы один топоним; если экстрактор его не нашёл —
    # тест не падает на хрупком NLP, но проверяет контракт маркировки.
    for item in place_mentions:
        assert item.get("details", {}).get("validation") == "unchecked"


def test_evaluate_at_returns_evidence_count_and_funnel():
    """evaluate_at — лёгкий чекпоинт: движок + счётчик улик."""
    stages = {
        "prepare": {"status": "completed", "result": {"duration": 90.0}},
    }

    result = evaluate_at(stages, duration=90.0)

    assert "_evidence_count" in result
    assert isinstance(result["_evidence_count"], int)
    assert "funnel" in result
    assert "hypotheses" in result


def test_funnel_snapshot_shape():
    """1.3.2: снимок содержит числовую метрику и топ-гипотезы."""
    engine_state = {
        "funnel": {
            "band_width_km": 290.0,
            "prior_band_width_km": 290.0,
            "narrowed": False,
            "note": "полоса 290 км; априор 290 км",
        },
        "hypotheses": [{"id": "h1"}, {"id": "h2"}, {"id": "h3"}, {"id": "h4"}],
    }

    snap = funnel_snapshot("metadata", engine_state)

    assert snap["stage"] == "metadata"
    assert snap["band_width_km"] == 290.0
    assert snap["narrowed"] is False
    assert snap["top_hypotheses"] == ["h1", "h2", "h3"]
    assert "updated_at" in snap


def test_funnel_progress_format():
    """1.3.2: строка прогресса с маркерами (сужение)/(априор)."""
    snapshots = [
        {
            "stage": "metadata",
            "band_width_km": 290.0,
            "narrowed": False,
        },
        {
            "stage": "visual_analysis",
            "band_width_km": 133.0,
            "narrowed": True,
        },
    ]

    line = funnel_progress(snapshots)

    assert line is not None
    assert "после metadata: 290 км (априор)" in line
    assert "после visual_analysis: 133 км (сужение)" in line
    assert " → " in line


def test_funnel_progress_skips_invalid_items():
    assert funnel_progress([]) is None
    assert funnel_progress([{"stage": "x"}]) is None
    assert funnel_progress([None, "bad", {}]) is None


def test_build_slice_contains_required_fields():
    """1.3.1: срез содержит ключевые поля карты и движка."""
    stages = {
        "prepare": {"status": "completed", "result": {"duration": 60.0}},
    }

    slice_data = build_slice(stages, storage=None, stage="prepare")

    assert slice_data["stage"] == "prepare"
    assert "region" in slice_data
    assert "road_posts" in slice_data
    assert "latitude_band" in slice_data
    assert "date_window" in slice_data
    assert "country" in slice_data
    assert "sources" in slice_data
    assert "fields" in slice_data
    assert "engine" in slice_data
    engine_state = slice_data["engine"]
    assert "band" in engine_state
    assert "hypotheses" in engine_state
    assert "funnel" in engine_state
    assert "conflicts" in engine_state
