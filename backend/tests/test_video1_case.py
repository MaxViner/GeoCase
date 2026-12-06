"""Тестовый кейс «видео 1»: исчезнувшая деревня Тверской области.

Эталон пользователя: при отсутствии решающих визуальных якорей сервис
должен выдать не псевдогеолокацию, а честное аналитическое сужение:

- отказ от точных координат (вердикт + уровень точности L0–L2);
- перечень отсутствующих/непросмотренных якорей и что доснять;
- архетипы кандидатов (классы мест) вместо пустой сетки;
- приоритеты районов Тверской;
- связку «12 дворов на старой карте» + «поляна у дороги» в гипотезу
  исчезнувшей деревни (правило R11).

Фикстура — срез реальных данных job 3461ada6a79a4d4392ec7f2989dae817
(файл 1.mp4): speech-сегменты, гео-улики детектора, собранные улики.
Тест не трогает сеть и модели: движок и рендер детерминированы.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.engine import archetypes as archetypes_layer
from app.services.geoInspectorService import geo_claims
from app.services.geoInspectorService.geo import summarize


FIXTURE = Path(__file__).parent / "fixtures" / "video1_location.json"


@pytest.fixture(scope="module")
def raw():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def dossier(raw):
    # Число дворов живёт в речи (claim), а не в уликах детектора:
    # конвертер превращает его в контрактную улику settlement_trace.
    extra = geo_claims.claim_evidence(raw["stages"], raw["duration"])
    return summarize(
        list(raw["evidence"]) + extra,
        raw["profile"],
        raw["duration"],
        resolve_network=False,
        stages=raw["stages"],
    )


def test_claim_house_count_becomes_settlement_trace(raw):
    clues = geo_claims.claim_evidence(raw["stages"], raw["duration"])

    assert clues, "в речи есть «12 дворов на старой карте»"

    trace = clues[0]
    assert trace["kind"] == "settlement_trace"
    assert trace["details"]["house_count"] == 12
    # Утверждение автора, а не сверенный факт: издание карты не проверено.
    assert trace["details"]["map_edition_unverified"] is True


def test_village_site_hypothesis_is_derived(dossier):
    rules = {item["rule_id"] for item in dossier["hypotheses"]}

    # Связка «следы поселения + дорога» даёт собственную гипотезу R11.
    assert "R11" in rules


def test_village_site_carries_house_count(dossier):
    r11 = next(
        item for item in dossier["hypotheses"]
        if item["rule_id"] == "R11"
    )

    assert (r11.get("implies") or {}).get("house_count") == 12
    assert r11.get("narrowed") is False


def test_no_fake_coordinates(dossier):
    # Решающих якорей нет — координат быть не должно.
    assert not dossier["coordinates"]

    audit = dossier["anchor_audit"]
    assert audit["decisive"] == []
    assert audit["precision"] in ("L0", "L1", "L2")


def test_verdict_is_honest_about_limits(dossier):
    verdict = dossier["anchor_audit"]["verdict"]

    assert "координат" in verdict.casefold()
    assert "нельзя" in verdict.casefold() or "нельзя" in dossier["summary"].casefold()


def test_absent_and_unsearched_are_distinguished(dossier):
    audit = dossier["anchor_audit"]

    # Часть якорей не проверялась (нет читаемых знаков), часть просто
    # отсутствует — это разные статусы, и путать их нельзя.
    assert isinstance(audit["absent"], list)
    assert isinstance(audit["not_searched"], list)


def test_next_best_input_lists_decisive_first(dossier):
    nxt = dossier["anchor_audit"]["next_best_input"]

    assert nxt, "должно быть понятно, что доснять"
    # Решающие классы идут первыми в списке досылки.
    assert nxt[0]["strength"] == "decisive"
    assert all(item["ask"] for item in nxt)


def test_archetype_candidates_replace_empty_grid(dossier):
    rules = [item["rule_id"] for item in dossier["hypotheses"]]

    # Архетипы (классы мест) присутствуют; это не чистая сетка P0.
    assert "P1" in rules

    archetypes = [
        item for item in dossier["hypotheses"]
        if item["rule_id"] == "P1"
    ]
    assert all(item.get("archetype") for item in archetypes)


def test_region_priorities_apply_for_tver(raw):
    note = archetypes_layer.region_priority_note(
        {"region": [56.0, 58.6, 31.0, 37.5]}
    )

    assert note["applies"] is True
    assert note["regions"]["A"], "высокий приоритет районов не пуст"


def test_summary_mentions_search_methodology(dossier):
    text = dossier["summary"]

    # Методика поиска и вердикт живут в шаблонном рендере, без LLM.
    assert "Достижимая точность" in text
    assert "Проверка" in text or "признаки" in text.casefold()
