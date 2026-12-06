"""P0-2: карта REQUIRES/OPTIONAL и остановка зависимых стадий."""

from __future__ import annotations

from pathlib import Path

from app.core import executor
from app.core.pipeline import (
    OPTIONAL,
    REQUIRES,
    STAGES,
    blocked_by,
    unavailable_optional,
)


def _state(status: str = "completed") -> dict:
    return {"status": status, "result": {}}


def test_dependency_map_covers_every_stage():
    assert set(REQUIRES) == set(STAGES)
    assert set(OPTIONAL) == set(REQUIRES)

    # Автоотбор кадров — подэтап visual_analysis, а не отдельная стадия.
    assert "frame_selection" not in STAGES
    assert "map_area" in STAGES
    # Геометрический канал замыкает цепочку: ему нужна готовая карта.
    assert STAGES[-1] == "geo_match"
    assert STAGES[-2] == "map_area"

    for stage in REQUIRES:
        assert not set(REQUIRES[stage]) & set(OPTIONAL[stage]), stage


def test_blocked_by_reports_failed_dependency():
    stages = {
        "prepare": _state(),
        "visual_analysis": _state("failed"),
    }

    reason = blocked_by(stages, "structure")

    assert reason is not None
    assert "visual_analysis" in reason
    assert "failed" in reason


def test_blocked_by_allows_completed_dependencies():
    stages = {
        "prepare": _state(),
        "visual_analysis": _state(),
    }

    assert blocked_by(stages, "structure") is None


def test_unavailable_optional_lists_failed_and_skipped_sources():
    stages = {
        "prepare": _state(),
        "metadata": _state("failed"),
        "speech": _state("skipped"),
        "visual_analysis": _state(),
    }

    assert unavailable_optional(stages, "location_evidence") == [
        "metadata",
        "speech",
    ]


def _snapshot(stage: str, statuses: dict[str, str]) -> dict:
    return {
        "options": {stage: True},
        "stages": {
            name: _state(status)
            for name, status in statuses.items()
        },
    }


def test_failed_stage_marks_dependent_skipped(monkeypatch):
    marks = []
    calls = []

    monkeypatch.setattr(
        executor,
        "load_job",
        lambda job_id: _snapshot(
            "structure",
            {"prepare": "completed", "visual_analysis": "failed"},
        ),
    )
    monkeypatch.setattr(
        executor,
        "_mark_stage",
        lambda job_id, stage, patch: marks.append((stage, patch)),
    )
    monkeypatch.setattr(
        executor,
        "run_stage",
        lambda **kwargs: calls.append(kwargs) or {},
    )

    executor._run_selected_stage("job", "structure")

    assert calls == []
    assert marks
    assert marks[0][0] == "structure"
    assert marks[0][1]["status"] == "skipped"
    assert "visual_analysis" in marks[0][1]["note"]


def test_optional_failure_is_recorded_in_note(monkeypatch):
    completed = []

    monkeypatch.setattr(
        executor,
        "load_job",
        lambda job_id: _snapshot(
            "location_evidence",
            {
                "prepare": "completed",
                "metadata": "failed",
                "visual_analysis": "completed",
            },
        ),
    )
    monkeypatch.setattr(
        executor,
        "job_folder",
        lambda job_id: Path("."),
    )
    monkeypatch.setattr(
        executor,
        "run_stage",
        lambda **kwargs: {
            "note": "Досье собрано.",
            "observations": [],
        },
    )
    monkeypatch.setattr(
        executor,
        "_complete_stage",
        lambda *args: completed.append(args),
    )
    monkeypatch.setattr(executor, "_begin_stage", lambda *args: None)

    executor._run_selected_stage("job", "location_evidence")

    assert completed
    assert "Недоступны источники: metadata." in completed[0][2]["note"]
