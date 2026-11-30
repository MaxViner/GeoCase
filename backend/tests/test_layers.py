"""P1-1: граница API-слоя и core-слоя.

API — только транспорт (`app/api`). Всё остальное (`app/core`,
`app/services`, `app/storage`, …) не должно импортировать
FastAPI/uvicorn/starlette. Логику retry проверяем напрямую, без
поднятия HTTP-сервера.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.utils.errors import JobNotFound


ROOT = Path(__file__).resolve().parent.parent / "app"
API = ROOT / "api"
ENTRYPOINTS = {ROOT / "main.py"}
TRANSPORT = {"fastapi", "uvicorn", "starlette"}


def _module_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)

        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module.split(".")[0])

    return modules


def test_core_does_not_import_transport():
    offenders = []

    for path in ROOT.rglob("*.py"):
        if API in path.parents or path in ENTRYPOINTS:
            continue

        if "__pycache__" in path.parts:
            continue

        if _module_imports(path) & TRANSPORT:
            offenders.append(str(path.relative_to(ROOT)))

    assert offenders == []


def test_api_layer_delegates_retry_to_core():
    from app.api.endpoints import jobs as api_jobs
    from app.core import executor

    assert api_jobs.retry_stage_job is executor.retry_stage


def _stages_with_text():
    item = {
        "id": "text-1",
        "source": "visual_analysis",
        "text": "СТЕЛА ГОРОД",
        "start": 1.0,
        "recognition_score": 0.9,
        "frame_artifact": "runs/a/frame.jpg",
        "data": {"kind": "text_observation"},
    }
    repeat = {
        **item,
        "id": "text-2",
        "start": 61.0,
    }

    return {
        "prepare": {
            "status": "completed",
            "result": {"duration": 120.0},
        },
        "scenes": {
            "status": "completed",
            "result": {"intervals": [[0.0, 60.0], [60.0, 120.0]]},
        },
        "speech": {
            "status": "completed",
            "result": {
                "segments": [
                    {"start": 0.0, "end": 5.0, "text": "Мы едем в город."},
                ],
            },
            "observations": [],
        },
        "visual_analysis": {
            "status": "completed",
            "result": {
                "frames": [{
                    "timestamp": 1.0,
                    "artifact": "runs/a/frame.jpg",
                    "text_observations": [item, repeat],
                }],
                "text_observations": [item, repeat],
            },
            "observations": [item, repeat],
        },
    }


def test_three_stages_run_without_http_server():
    from app.services.summarizationService.context import extract_structure
    from app.services.summarizationService.summary import extract_summary
    from app.services.summarizationService.video_structure import (
        extract_video_structure,
    )

    class FakeStorage:
        def resolve(self, artifact):
            return Path("missing") / artifact

    stages = _stages_with_text()
    storage = FakeStorage()

    structure = extract_structure(storage, stages, lambda *args: None)
    summary = extract_summary(storage, stages, lambda *args: None)
    sections = extract_video_structure(storage, stages, lambda *args: None)

    assert structure["text_groups"]
    assert summary["topics"] or summary["theses"]
    assert sections["sections"]


def test_retry_stage_is_core_logic():
    from app.core.executor import _stages_for_retry

    assert "ocr" not in _stages_for_retry("scenes")
    assert "ocr" not in _stages_for_retry("visual_analysis")

    with pytest.raises(JobNotFound):
        from app.core.executor import retry_stage

        retry_stage("0" * 32, "unknown")
