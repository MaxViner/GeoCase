"""P0-5: схема параметров и доказательство живости опций.

Каждый видимый параметр должен менять вывод своей стадии или
потребляться реальным обработчиком — не быть «чекбоксом ради
галочки». Legacy-поля скрыты, но остаются совместимыми.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.jobs import stage_enabled
from app.core.pipeline import STAGES
from app.models.models import AnalyzeOptions
from app.core.parameters import (
    BY_ID,
    BY_STAGE,
    PARAMETERS,
    VISIBLE,
    defaults,
    schema,
)
from app.services.audioService import speech
from app.services.mediaService.frames import analysis_frame_count
from app.services.visualAnalysisService import stage as visual_stage


def test_visible_schema_covers_every_default():
    payload = schema()
    ids = {item["id"] for item in payload["parameters"]}

    assert ids == {item.id for item in VISIBLE}
    assert set(defaults(visible_only=True)) == ids
    assert payload["groups"]


def test_every_parameter_has_type_and_quality_flag():
    for parameter in PARAMETERS:
        as_dict = parameter.as_dict()

        assert as_dict["kind"] in {"bool", "int", "enum"}
        assert isinstance(as_dict["affects_quality"], bool)
        assert isinstance(as_dict["requires_model"], bool)

        if as_dict["kind"] == "enum":
            assert as_dict["choices"]
        if as_dict["kind"] == "int":
            assert as_dict["minimum"] is not None
            assert as_dict["maximum"] is not None


def test_hidden_legacy_parameters_are_not_in_ui():
    hidden = {item.id for item in PARAMETERS if not item.visible}

    assert hidden == {
        "scene_objects",
        "faces",
        "visual_profile",
        "road_geometry",
        "comprehension",
        "landmarks",
        "ai_prompt",
    }
    assert not hidden & {item.id for item in VISIBLE}


def test_model_fields_are_generated_from_schema():
    assert set(AnalyzeOptions.model_fields) == set(BY_ID)


@pytest.mark.parametrize("stage", STAGES)
def test_stage_toggle_changes_stage_enablement(stage):
    parameter = BY_STAGE.get(stage)

    if parameter is None:
        # prepare/scenes всегда включены как обязательная база.
        assert stage in {"prepare", "scenes"}

        return

    assert stage_enabled(stage, {parameter.id: True}) is True
    assert stage_enabled(stage, {parameter.id: False}) is False


def test_ocr_toggle_skips_substage(monkeypatch):
    calls = []

    def fake_run(*args, **kwargs):
        calls.append(True)

        return {
            "observations": [],
            "raw": [],
            "counts": {},
            "fallback": False,
            "note": "",
            "error": None,
            "errors": [],
        }

    monkeypatch.setattr(visual_stage.text, "run", fake_run)

    visual_stage._run_text(
        [],
        object(),
        {"ocr": False},
        lambda *args: None,
        0,
    )
    assert calls == []

    visual_stage._run_text(
        [],
        object(),
        {"ocr": True},
        lambda *args: None,
        0,
    )
    assert calls


def test_max_frames_changes_frame_budget():
    assert analysis_frame_count({"max_frames": 10}) == 10
    assert analysis_frame_count({"max_frames": 10}) != analysis_frame_count({})


def test_language_and_whisper_model_reach_transcribe(monkeypatch):
    captured = {}

    class FakeInfo:
        language = "en"
        language_probability = 0.91

    class FakeModel:
        def transcribe(self, path, **kwargs):
            captured["path"] = path
            captured["kwargs"] = kwargs

            return [], FakeInfo()

    class FakeStorage:
        folder = Path(".")

        def run_path(self, name):
            return Path(name)

    def fake_model(name):
        captured["model"] = name
        return FakeModel()

    monkeypatch.setattr(speech, "speech_model", fake_model)
    monkeypatch.setattr(speech, "extract_audio", lambda *args: None)
    monkeypatch.setattr(
        speech,
        "assign_speakers",
        lambda *args: ([], [], None),
    )
    monkeypatch.setattr(
        speech,
        "_build_observations",
        lambda **kwargs: [],
    )

    speech.extract_speech(
        FakeStorage(),
        Path("video.mp4"),
        {"has_audio": True, "duration": 10.0},
        {"whisper_model": "medium", "language": "en"},
        lambda *args: None,
    )

    assert captured["model"] == "medium"
    assert captured["kwargs"]["language"] == "en"


def test_incompatible_explicit_combination_is_rejected():
    with pytest.raises(ValueError):
        AnalyzeOptions(visual_analysis=False, ocr=True)


def test_implicit_dependency_is_disabled_silently():
    options = AnalyzeOptions(visual_analysis=False)

    assert options.ocr is False


def test_unknown_option_is_rejected():
    with pytest.raises(ValueError):
        AnalyzeOptions(unknown_option=True)
