"""P0-3: фильтр галлюцинаций ASR и вес непроверенных топонимов."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from app.services.audioService import speech as speech_stage
from app.services.audioService.asr_filter import filter_segments
from app.services.geoInspectorService.location import (
    _mark_unvalidated,
    _uncertain_segments,
)


def _segment(
    text: str,
    *,
    start: float = 0.0,
    end: float = 2.0,
    avg_logprob: float = -0.2,
    no_speech_prob: float = 0.05,
    uncertain: bool = False,
) -> dict:
    return {
        "start": start,
        "end": end,
        "text": text,
        "avg_logprob": avg_logprob,
        "no_speech_prob": no_speech_prob,
        "uncertain": uncertain,
    }


def test_low_confidence_segment_is_dropped():
    kept, report = filter_segments([
        _segment("Мы едем в Тверь.", avg_logprob=-1.4),
    ])

    assert kept == []
    assert report["rejected"] == 1
    assert report["reasons"]["низкая достоверность распознавания"] == 1
    assert report["note"]


def test_high_no_speech_probability_is_dropped():
    kept, _ = filter_segments([
        _segment("Тишина в лесу.", no_speech_prob=0.92),
    ])

    assert kept == []


def test_empty_and_long_thin_passages_are_dropped():
    kept, report = filter_segments([
        _segment("   "),
        _segment("да", start=0.0, end=40.0),
    ])

    assert kept == []
    assert report["reasons"]["пустой текст"] == 1
    assert report["reasons"]["длинный пустой пассаж"] == 1


def test_subtitle_placeholder_is_dropped():
    kept, report = filter_segments([
        _segment("Спасибо за просмотр!"),
    ])

    assert kept == []
    assert report["reasons"]["типовая субтитровая заглушка"] == 1


def test_repeated_phrase_is_dropped_after_limit():
    kept, report = filter_segments([
        _segment("Подписывайтесь", start=0.0),
        _segment("Подписывайтесь", start=3.0),
        _segment("Подписывайтесь", start=6.0),
    ])

    assert len(kept) == 2
    assert report["reasons"]["повторяющаяся фраза"] == 1


def test_soft_confidence_is_kept_but_marked_uncertain():
    kept, _ = filter_segments([
        _segment("Деревня Сосновка.", avg_logprob=-0.75),
    ])

    assert len(kept) == 1
    assert kept[0]["uncertain"] is True


def test_clean_speech_is_kept_untouched():
    kept, report = filter_segments([
        _segment("Мы свернули к деревне Сосновка."),
    ])

    assert len(kept) == 1
    assert kept[0]["uncertain"] is False
    assert report["rejected"] == 0


def test_uncertain_speech_observation_is_detected():
    item = {
        "data": {
            "segments": [
                {"text": "раз", "uncertain": False},
                {"text": "два", "uncertain": True},
            ],
        },
    }

    assert _uncertain_segments(item) is True
    assert _uncertain_segments({"data": {}}) is False


def test_unvalidated_place_mention_gets_lower_weight_and_mark():
    found = {
        "kind": "place_mention",
        "confidence": 0.45,
        "details": {"place": "деревня Сосновка"},
    }

    _mark_unvalidated(found, {})

    assert found["confidence"] < 0.45
    assert found["details"]["validation"] == "unverified"
    assert "не проверено" in found["details"]["validation_note"]


def test_uncertain_speech_place_mention_is_weighted_less_than_certain():
    certain = {
        "kind": "place_mention",
        "confidence": 0.45,
        "details": {},
    }
    doubtful = {
        "kind": "place_mention",
        "confidence": 0.45,
        "details": {},
    }

    _mark_unvalidated(certain, {})
    _mark_unvalidated(
        doubtful,
        {"data": {"segments": [{"uncertain": True}]}},
    )

    assert doubtful["confidence"] < certain["confidence"]


def test_coordinates_are_not_marked_unvalidated():
    found = {
        "kind": "coordinates",
        "confidence": 0.85,
        "details": {},
    }

    _mark_unvalidated(found, {})

    assert found["confidence"] == 0.85
    assert "validation" not in found["details"]


def _whisper_segment(text, start, end, avg_logprob, no_speech_prob):
    return SimpleNamespace(
        text=text,
        start=start,
        end=end,
        avg_logprob=avg_logprob,
        no_speech_prob=no_speech_prob,
        words=[],
    )


def test_speech_stage_filters_noise_before_observations(monkeypatch):
    noise = [
        _whisper_segment(
            "Спасибо за просмотр!",
            0.0,
            2.0,
            -0.2,
            0.05,
        ),
        _whisper_segment(
            "Мы едем в Тверь.",
            2.0,
            5.0,
            -0.2,
            0.05,
        ),
        _whisper_segment(
            "фантомный топоним",
            5.0,
            8.0,
            -1.6,
            0.1,
        ),
    ]

    class FakeModel:
        def transcribe(self, path, **kwargs):
            info = SimpleNamespace(
                language="ru",
                language_probability=0.9,
            )

            return iter(noise), info

    class FakeStorage:
        folder = Path(".")

        def run_path(self, name):
            return Path(name)

        def relative(self, path):
            return str(path)

    monkeypatch.setattr(
        speech_stage,
        "speech_model",
        lambda name: FakeModel(),
    )
    monkeypatch.setattr(
        speech_stage,
        "extract_audio",
        lambda *args: None,
    )
    monkeypatch.setattr(
        speech_stage,
        "assign_speakers",
        lambda audio, segments: (segments, [], None),
    )

    result = speech_stage.extract_speech(
        FakeStorage(),
        Path("video.mp4"),
        {"has_audio": True, "duration": 10.0},
        {"whisper_model": "small", "language": "ru"},
        lambda *args: None,
    )

    texts = [item["text"] for item in result["segments"]]

    assert texts == ["Мы едем в Тверь."]
    assert result["asr_filter"]["rejected"] == 2
    assert result["note"]
    assert result["observations"]
