"""P0-4: валидация топонимов через Nominatim."""

from __future__ import annotations

import pytest

from app.services.evidence.contract import enrich_evidence
from app.services.geoInspectService import place_validation
from app.services.geoInspectService.location import (
    _validate_place,
)
from app.services.geoInspectService.place_validation import (
    NominatimValidator,
)
from app.services.reportingService.hypotheses import engine


class FakeValidator:
    def __init__(self, status: str, **payload):
        self.status = status
        self.payload = payload

    def validate(self, text: str) -> dict:
        return {"status": self.status, **self.payload}


@pytest.fixture(autouse=True)
def _clean_cache():
    place_validation.reset_cache()
    yield
    place_validation.reset_cache()


def _mention(confidence: float = 0.45) -> dict:
    return {
        "kind": "place_mention",
        "label": "Возможное упоминание места",
        "text": "деревня Сосновка",
        "confidence": confidence,
        "country_hints": {},
        "details": {"place": "деревня Сосновка"},
    }


def _r2_hypotheses(found: dict) -> list[dict]:
    enriched = enrich_evidence([found], duration=60.0)
    result = engine.run(enriched, {"region": [56.0, 59.0]})

    return [
        item for item in result["hypotheses"]
        if item.get("rule_id") == "R2"
    ]


def test_confirmed_toponym_gets_precision_and_coordinates():
    found = _mention()

    _validate_place(
        found,
        {},
        FakeValidator(
            "confirmed",
            precision="village",
            lat=56.5,
            lon=35.1,
            display_name="деревня Сосновка, Тверская область",
        ),
    )

    assert found["kind"] == "place_mention"
    assert found["details"]["validation"] == "confirmed"
    assert found["details"]["precision"] == "village"
    assert found["details"]["latitude"] == 56.5
    assert found["details"]["longitude"] == 35.1
    assert found["confidence"] > 0.45


def test_unknown_toponym_does_not_create_r2_hypothesis():
    found = _mention()

    _validate_place(found, {}, FakeValidator("unknown"))

    assert found["kind"] == "text"
    assert found["details"]["validation"] == "unknown"
    assert found["confidence"] < 0.45
    assert _r2_hypotheses(found) == []


def test_confirmed_toponym_still_supports_r2():
    found = _mention()

    _validate_place(
        found,
        {},
        FakeValidator("confirmed", precision="village", lat=56.5, lon=35.1),
    )

    assert _r2_hypotheses(found)


def test_unavailable_service_keeps_clue_with_lower_weight_and_note():
    found = _mention()

    _validate_place(
        found,
        {},
        FakeValidator("unavailable", reason="таймаут"),
    )

    assert found["kind"] == "place_mention"
    assert found["details"]["validation"] == "unverified"
    assert "Nominatim недоступен" in found["details"]["validation_note"]
    assert found["confidence"] < 0.45


def test_coordinates_are_not_sent_to_nominatim():
    found = {
        "kind": "coordinates",
        "label": "Координаты",
        "text": "56.5, 35.1",
        "confidence": 0.85,
        "details": {},
    }
    validator = FakeValidator("unknown")

    _validate_place(found, {}, validator)

    assert found["kind"] == "coordinates"
    assert found["confidence"] == 0.85


def test_unknown_result_is_cached(monkeypatch):
    calls = []

    def fake_request(query):
        calls.append(query)
        return []

    monkeypatch.setattr(place_validation, "_request", fake_request)
    monkeypatch.setattr(place_validation, "_wait_for_slot", lambda: None)

    validator = NominatimValidator()
    first = validator.validate("деревня Сосновка")
    second = validator.validate("деревня  Сосновка")

    assert first["status"] == "unknown"
    assert second["status"] == "unknown"
    assert calls == ["деревня Сосновка"]


def test_request_failure_disables_further_lookups(monkeypatch):
    calls = []

    def fake_request(query):
        calls.append(query)
        raise TimeoutError("нет ответа")

    monkeypatch.setattr(place_validation, "_request", fake_request)
    monkeypatch.setattr(place_validation, "_wait_for_slot", lambda: None)

    validator = NominatimValidator()
    first = validator.validate("деревня Сосновка")
    second = validator.validate("село Дубровка")

    assert first["status"] == "unavailable"
    assert second["status"] == "unavailable"
    assert calls == ["деревня Сосновка"]
    assert validator.note()


def test_lookup_limit_degrades_without_network(monkeypatch):
    calls = []
    monkeypatch.setattr(
        place_validation,
        "_request",
        lambda query: calls.append(query) or [],
    )
    monkeypatch.setattr(place_validation, "_wait_for_slot", lambda: None)

    validator = NominatimValidator(max_lookups=1)

    assert validator.validate("деревня Сосновка")["status"] == "unknown"
    assert validator.validate("село Дубровка")["status"] == "unavailable"
    assert calls == ["деревня Сосновка"]
    assert validator.note()


def test_precision_is_extracted_from_nominatim_payload(monkeypatch):
    payload = [{
        "lat": "56.5",
        "lon": "35.1",
        "addresstype": "town",
        "display_name": "Торжок, Тверская область",
    }]

    monkeypatch.setattr(place_validation, "_request", lambda query: payload)
    monkeypatch.setattr(place_validation, "_wait_for_slot", lambda: None)

    result = NominatimValidator().validate("Торжок")

    assert result["status"] == "confirmed"
    assert result["precision"] == "town"
    assert result["lat"] == 56.5
    assert result["lon"] == 35.1
