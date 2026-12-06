"""Сценарии обращения к Koda workflow через AI.

Сценарий 1 (этап location_prompt): отчёт → поисковый промпт + гипотезы
о месте съёмки (JSON), с graceful-фолбэком на обычный текст.

Сценарий 2 (кнопка «Получить AI описание»): кадр объекта → описание с
акцентом на координатоопределяющие объекты; если объект не опознан —
scene_description с измеримыми признаками для привязки.

AI-клиент мокается: тесты не ходят в сеть.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services.aiService import describe, location_prompt


FIXTURES = Path(__file__).resolve().parent / "fixtures"
SAMPLE_FRAME = FIXTURES / "sample.jpg"


class FakeStorage:
    """Минимальное хранилище задания для build_location_prompt."""

    def __init__(self, root: Path):
        self.folder = root
        self.job_json = root / "job.json"

    def save_text(self, name: str, text: str) -> Path:
        path = self.folder / name
        path.write_text(text, encoding="utf-8")
        return path

    def relative(self, path: Path) -> str:
        return path.name

    def resolve(self, artifact: str) -> Path:
        return SAMPLE_FRAME


def _settings(**overrides) -> dict:
    base = {
        "api_key": "test-key",
        "provider": "test",
        "model": "test-model",
        "web_search": False,
    }
    base.update(overrides)
    return base


# ─────────────── Сценарий 1: location_prompt ───────────────


@pytest.fixture
def prompt_env(monkeypatch, tmp_path):
    """Окружение этапа: отчёт, настройки и запись вызовов клиента."""

    calls = {}

    monkeypatch.setattr(
        location_prompt,
        "_get_active_settings",
        lambda: _settings(),
    )
    monkeypatch.setattr(
        location_prompt,
        "render_evidence_json",
        lambda job: {
            "video": {"name": "video.mp4"},
            "summary": {"overview": "церковь у реки"},
            "text_clues": [],
            "road": {},
            "landmarks": {},
            "transcript": {},
            "structure": {},
        },
    )

    def fake_generate_text(prompt, **kwargs):
        calls["prompt"] = prompt
        calls["kwargs"] = kwargs
        return {
            "text": calls.get("answer", ""),
            "provider": "test",
            "model": "test-model",
            "sources": [],
        }

    monkeypatch.setattr(
        location_prompt.client,
        "generate_text",
        fake_generate_text,
    )

    return {
        "storage": FakeStorage(tmp_path),
        "calls": calls,
        "progress": lambda percent, message: None,
    }


def test_location_prompt_returns_hypotheses(prompt_env):
    """JSON-ответ AI даёт промпт, гипотезы и поисковые запросы."""

    prompt_env["calls"]["answer"] = json.dumps({
        "search_prompt": "Ищи шатровую церковь у реки в Тверской области.",
        "hypotheses": [
            {
                "place": "Тверь, церковь у реки",
                "region": "Тверская область",
                "confidence": "high",
                "reason": "кирпичный шатровый храм",
                "next_check": "панорамы 2ГИС",
            },
            {
                "place": "Торжок",
                "confidence": "low",
                "reason": "похожая архитектура",
            },
        ],
        "search_queries": ["шатровая церковь Тверь", "Torzhok church"],
    })

    result = location_prompt.build_location_prompt(
        prompt_env["storage"],
        {},
        prompt_env["progress"],
    )

    assert result["prompt"].startswith("Ищи шатровую церковь")
    assert len(result["hypotheses"]) == 2
    assert result["hypotheses"][0]["confidence"] == "high"
    assert result["hypotheses"][0]["next_check"] == "панорамы 2ГИС"
    assert result["search_queries"] == [
        "шатровая церковь Тверь",
        "Torzhok church",
    ]
    assert result["artifact"] == "location_prompt.md"
    assert result["observations"][0]["data"]["is_coordinates"] is False
    assert "гипотез" in result["note"]


def test_location_prompt_requests_json_mode(prompt_env):
    """Клиент получает json_mode=True и системную инструкцию."""

    prompt_env["calls"]["answer"] = json.dumps({
        "search_prompt": "Промпт.",
        "hypotheses": [],
        "search_queries": [],
    })

    location_prompt.build_location_prompt(
        prompt_env["storage"],
        {},
        prompt_env["progress"],
    )

    assert prompt_env["calls"]["kwargs"]["json_mode"] is True
    assert prompt_env["calls"]["kwargs"]["system"] == location_prompt.SYSTEM
    assert "hypotheses" in prompt_env["calls"]["kwargs"]["system"]


def test_location_prompt_text_fallback(prompt_env):
    """Обычный текст без JSON не валит этап: это промпт без гипотез."""

    prompt_env["calls"]["answer"] = "Просто текстовый поисковый промпт."

    result = location_prompt.build_location_prompt(
        prompt_env["storage"],
        {},
        prompt_env["progress"],
    )

    assert result["prompt"] == "Просто текстовый поисковый промпт."
    assert result["hypotheses"] == []
    assert result["search_queries"] == []


def test_location_prompt_requires_api_key(monkeypatch, tmp_path):
    """Без ключа этап пропускается, а не падает."""

    monkeypatch.setattr(
        location_prompt,
        "_get_active_settings",
        lambda: _settings(api_key=""),
    )

    from app.utils.errors import SkipStage

    with pytest.raises(SkipStage):
        location_prompt.build_location_prompt(
            FakeStorage(tmp_path),
            {},
            lambda percent, message: None,
        )


def test_location_prompt_survives_report_failure(monkeypatch, tmp_path):
    """Если полный отчёт не собрался — работает fallback по stages."""

    monkeypatch.setattr(
        location_prompt,
        "_get_active_settings",
        lambda: _settings(),
    )

    def broken_report(job):
        raise RuntimeError("report is broken")

    monkeypatch.setattr(
        location_prompt,
        "render_evidence_json",
        broken_report,
    )
    monkeypatch.setattr(
        location_prompt.client,
        "generate_text",
        lambda prompt, **kwargs: {
            "text": json.dumps({"search_prompt": "Промпт."}),
            "provider": "test",
            "model": "test-model",
            "sources": [],
        },
    )

    result = location_prompt.build_location_prompt(
        FakeStorage(tmp_path),
        {},
        lambda percent, message: None,
    )

    assert result["prompt"] == "Промпт."
    assert result["hypotheses"] == []


def test_location_prompt_limits_hypotheses():
    """Нормализация: не больше 8 кандидатов, confidence из словаря."""

    payload = {
        "search_prompt": "Промпт.",
        "hypotheses": [
            {"place": f"место {index}", "confidence": "high"}
            for index in range(10)
        ],
    }

    parsed = location_prompt._parse_answer(json.dumps(payload))

    assert len(parsed["hypotheses"]) == 8
    assert parsed["hypotheses"][0]["confidence"] == "high"


# ─────────────── Сценарий 2: AI-описание кадра ───────────────


def test_describe_prompt_prioritizes_coordinate_objects():
    """Промпт требует искать объекты-маркеры координат и scene_description."""

    prompt = describe.DESCRIPTION_PROMPT.format(
        label="church",
        category="building",
    )

    assert "памятник" in prompt
    assert "известное здание" in prompt
    assert "scene_description" in prompt
    assert "ширина" in prompt
    assert "тип леса" in prompt
    assert "{label}" not in prompt
    assert "{category}" not in prompt


def test_describe_normalize_keeps_scene_description():
    """scene_description с измеримыми признаками сохраняется."""

    parsed = describe._parse_json(
        '{"summary": "река и лес", "identification": "", '
        '"scene_description": "река ~15 м, смешанный лес: берёза + ель", '
        '"features": ["обрывистый берег"], '
        '"place_hypotheses": [{"place": "Средняя полоса", '
        '"confidence": "medium", "reason": "берёза и ель"}]}'
    )

    normalized = describe._normalize(parsed)

    assert normalized["identification"] == ""
    assert "15 м" in normalized["scene_description"]
    assert "ель" in normalized["scene_description"]
    assert normalized["features"] == ["обрывистый берег"]
    assert normalized["place_hypotheses"][0]["confidence"] == "medium"


def test_describe_normalize_fallback():
    """Не-JSON ответ становится summary, остальное пустое."""

    normalized = describe._normalize(
        describe._parse_json("не json вообще"),
    )

    assert normalized["summary"] == "не json вообще"
    assert normalized["scene_description"] == ""
    assert normalized["place_hypotheses"] == []


def test_describe_unique_object_returns_scene(monkeypatch):
    """Кнопка описания: кадр → JSON → описание со сценой для привязки."""

    calls = {}

    monkeypatch.setattr(
        describe,
        "_get_active_settings",
        lambda: _settings(),
    )

    def fake_describe_image(image_bytes, mime_type, prompt, **kwargs):
        calls["image_bytes"] = image_bytes
        calls["mime_type"] = mime_type
        calls["prompt"] = prompt
        calls["kwargs"] = kwargs
        return {
            "text": json.dumps({
                "summary": "кирпичный храм у реки",
                "identification": "",
                "scene_description": (
                    "река шириной ~20 м, смешанный лес, "
                    "грунтовая обочина"
                ),
                "features": ["кирпичная кладка"],
                "place_hypotheses": [
                    {"place": "Тверская область", "confidence": "low"}
                ],
                "search_queries": ["кирпичный храм у реки"],
            }),
            "provider": "test",
            "model": "test-model",
            "sources": [],
        }

    monkeypatch.setattr(
        describe.client,
        "describe_image",
        fake_describe_image,
    )

    item = {
        "label": "church",
        "label_ru": "храм",
        "category": "building",
        "best_frame": "frames/0001.jpg",
        "best_timestamp": 12.5,
    }
    result = {
        "frames": [
            {
                "artifact": "frames/0001.jpg",
                "objects": [
                    {"label": "church", "bbox": [0.1, 0.1, 0.5, 0.5]},
                ],
            },
        ],
    }

    out = describe.describe_unique_object(
        FakeStorage(Path(".")),
        item,
        result,
    )

    description = out["description"]

    assert description["summary"] == "кирпичный храм у реки"
    assert "20 м" in description["scene_description"]
    assert description["place_hypotheses"][0]["place"] == "Тверская область"
    assert description["provider"] == "test"
    assert out["image"]["artifact"] == "frames/0001.jpg"
    assert out["image"]["timestamp"] == 12.5

    # Модель получила изображение и просьбу вернуть строгий JSON.
    assert calls["image_bytes"]
    assert calls["mime_type"] == "image/jpeg"
    assert "scene_description" in calls["prompt"]
    assert calls["kwargs"]["json_mode"] is True


def test_describe_web_search_uses_scene_description(monkeypatch):
    """Веб-поиск по описанию учитывает сцену, а не только summary."""

    seen = {}

    def fake_generate_text(prompt, **kwargs):
        seen["prompt"] = prompt
        seen["kwargs"] = kwargs
        return {
            "text": "Похожие места найдены.",
            "provider": "test",
            "model": "test-model",
            "sources": [{"title": "Пример", "url": "https://example.com"}],
        }

    monkeypatch.setattr(
        describe.client,
        "generate_text",
        fake_generate_text,
    )

    web = describe._web_search({
        "identification": "",
        "summary": "река",
        "scene_description": "ширина реки ~15 метров",
        "features": [],
    })

    assert web["text"] == "Похожие места найдены."
    assert "15 метров" in seen["prompt"]
    assert seen["kwargs"]["web_search"] is True
