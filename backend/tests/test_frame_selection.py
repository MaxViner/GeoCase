"""P1-6: автоматический отбор кадров (frame_selection)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.config import MAX_ANALYSIS_FRAMES, STAGE_WEIGHTS
from app.core.pipeline import OPTIONAL, REQUIRES, STAGES
from app.services.visualAnalysisService.frameSelection import stage as selection_stage
from app.services.visualAnalysisService.frameSelection.clustering import (
    boundaries,
    cluster_samples,
)
from app.services.visualAnalysisService.frameSelection.scoring import (
    combine,
    frame_signals,
    score_samples,
)
from app.services.visualAnalysisService.frameSelection.selector import select_indices
from app.services.mediaService.frames import (
    analysis_frame_count,
    selection_frames,
)


def _gray(value: int = 128, size: int = 32) -> np.ndarray:
    return np.full((size, size), value, dtype=np.uint8)


def _checker(size: int = 32) -> np.ndarray:
    grid = np.indices((size, size)).sum(axis=0) % 2

    return (grid * 255).astype(np.uint8)


def _samples(count: int, duration: float = 60.0) -> list[dict]:
    return [
        {
            "timestamp": round(duration * (index + 0.5) / count, 3),
            "gray": _checker() if index % 2 else _gray(40 + index % 5),
        }
        for index in range(count)
    ]


class FakeStorage:
    def __init__(self, root: Path):
        self.folder = root
        self.run_dir = root / "run"
        self.run_dir.mkdir(parents=True, exist_ok=True)

    def run_path(self, name: str) -> Path:
        return self.run_dir / name

    def relative(self, path: Path) -> str:
        return Path(path).relative_to(self.folder).as_posix()

    def resolve(self, relative: str) -> Path:
        return self.folder / relative


def test_sharp_frame_scores_higher_than_flat():
    sharp = frame_signals(_checker())
    flat = frame_signals(_gray())

    assert combine(sharp) > combine(flat)
    assert sharp["sharpness"] > flat["sharpness"]
    assert sharp["edges"] > flat["edges"]


def test_motion_uses_previous_frame():
    still = frame_signals(_gray(10), _gray(10))
    moved = frame_signals(_checker(), _gray(10))

    assert moved["motion"] > still["motion"]


def test_histogram_clustering_splits_distinct_scenes():
    samples = (
        [{"timestamp": index * 0.5, "gray": _gray(20)} for index in range(4)]
        + [{"timestamp": 2.0 + index * 0.5, "gray": _gray(230)} for index in range(4)]
    )

    clusters = cluster_samples(samples)

    assert len(set(clusters)) == 2
    assert clusters[0] != clusters[-1]
    assert boundaries(clusters) == {4}


def test_scene_intervals_are_reused_as_clusters():
    stages = {
        "scenes": {
            "status": "completed",
            "result": {"intervals": [[0.0, 10.0], [10.0, 20.0]]},
        },
    }
    samples = [
        {"timestamp": 1.0, "gray": _gray()},
        {"timestamp": 5.0, "gray": _gray()},
        {"timestamp": 12.0, "gray": _gray()},
    ]

    assert cluster_samples(samples, stages) == [0, 0, 1]


def test_selector_fits_budget_and_keeps_clusters():
    samples = _samples(60)
    scores = [index / 60 for index in range(60)]
    clusters = [0] * 30 + [1] * 30

    selected = select_indices(
        samples,
        scores,
        clusters,
        duration=60.0,
        budget=5,
        rescue_interval=60.0,
    )

    assert 0 < len(selected) <= 5
    assert {clusters[index] for index in selected} == {0, 1}
    assert selected == sorted(selected)


def test_selector_handles_empty_single_and_identical_frames():
    assert select_indices([], [], [], 10.0, 10) == []

    single = [{"timestamp": 1.0, "gray": _gray()}]
    assert select_indices(single, [0.1], [0], 10.0, 10) == [0]

    identical = [
        {"timestamp": float(index), "gray": _gray()}
        for index in range(5)
    ]
    selected = select_indices(
        identical,
        [0.5] * 5,
        [0] * 5,
        duration=5.0,
        budget=3,
        rescue_interval=2.0,
    )

    assert 1 <= len(selected) <= 3
    assert len(set(selected)) == len(selected)


def test_budget_is_a_cap_not_a_target():
    count = analysis_frame_count({"max_frames": 17})

    assert count == 17
    assert count <= MAX_ANALYSIS_FRAMES
    assert analysis_frame_count({"max_frames_budget": 23}) == 23


def test_stage_writes_artifacts_and_metadata(monkeypatch, tmp_path):
    storage = FakeStorage(tmp_path)
    calls = []

    monkeypatch.setattr(
        selection_stage,
        "screening_frames",
        lambda video, folder, duration: _samples(10, duration),
    )
    monkeypatch.setattr(
        selection_stage,
        "extract_frame",
        lambda video, destination, timestamp: (
            calls.append(timestamp),
            destination.write_bytes(b"jpg"),
        ),
    )

    result = selection_stage.extract_frame_selection(
        storage,
        Path("video.mp4"),
        60.0,
        {"scenes": {"status": "failed", "result": {}}},
        {"max_frames": 4},
        lambda *args: None,
    )

    assert result["enabled"] is True
    assert result["scanned_frames"] == 10
    assert 0 < result["selected_frames"] <= 4
    assert result["budget"] == 4
    assert result["frames"]
    assert calls
    assert all(
        (tmp_path / frame["artifact"]).is_file()
        for frame in result["frames"]
    )
    assert (storage.run_dir / "frame_selection.json").is_file()


def test_stage_fails_honestly_when_screening_is_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(
        selection_stage,
        "screening_frames",
        lambda *args: [],
    )

    with pytest.raises(RuntimeError):
        selection_stage.extract_frame_selection(
            FakeStorage(tmp_path),
            Path("video.mp4"),
            60.0,
            {},
            {"max_frames": 4},
            lambda *args: None,
        )


def test_visual_analysis_falls_back_when_selection_missing(tmp_path):
    storage = FakeStorage(tmp_path)

    assert selection_frames({}, storage) == []
    assert selection_frames(
        {"frame_selection": {"status": "failed", "result": {}}},
        storage,
    ) == []


def test_selection_frames_are_reused_by_visual_analysis(tmp_path):
    storage = FakeStorage(tmp_path)
    artifact = storage.run_dir / "selected_000.jpg"
    artifact.write_bytes(b"jpg")
    stages = {
        "frame_selection": {
            "status": "completed",
            "result": {
                "enabled": True,
                "frames": [{
                    "timestamp": 12.5,
                    "artifact": storage.relative(artifact),
                    "score": 0.8,
                    "cluster": 0,
                }],
            },
        },
    }

    frames = selection_frames(stages, storage)

    assert len(frames) == 1
    assert frames[0]["timestamp"] == 12.5
    assert frames[0]["path"] == artifact


def test_selection_runs_inside_visual_analysis():
    # Автоотбор — первый подэтап visual_analysis, отдельной стадии нет.
    assert "frame_selection" not in STAGES
    assert "visual_analysis" in STAGES
    assert "frame_selection" not in REQUIRES
    assert "frame_selection" not in OPTIONAL["visual_analysis"]
    assert "frame_selection" not in STAGE_WEIGHTS
