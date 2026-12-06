"""Frontend sync: verify MapSearchPanel renders AI candidate/area layers."""

from __future__ import annotations

from pathlib import Path

FRONTEND = Path(__file__).resolve().parent.parent.parent / "frontend" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_map_search_panel_has_ai_candidate_and_area_layers():
    source = _read(FRONTEND / "components" / "mapSearchPanel" / "MapSearchPanel.jsx")

    assert "ai_candidate" in source, "Слой ai_candidate отсутствует"
    assert "ai_area" in source, "Слой ai_area отсутствует"
    assert "narrowed_area" in source, "Логика narrowed_area отсутствует"


def test_map_search_panel_ai_area_color():
    source = _read(FRONTEND / "components" / "mapSearchPanel" / "MapSearchPanel.jsx")

    assert "#f76707" in source, "Цвет оранжевого круга AI-зоны не найден"


def test_map_search_panel_ai_candidate_color():
    source = _read(FRONTEND / "components" / "mapSearchPanel" / "MapSearchPanel.jsx")

    assert "#ae3ec9" in source, "Цвет фиолетового маркера AI-кандидата не найден"


def test_map_search_panel_has_ai_list_ui():
    source = _read(FRONTEND / "components" / "mapSearchPanel" / "MapSearchPanel.jsx")

    assert "Кандидаты AI" in source, "UI-блок 'Кандидаты AI' отсутствует"
    assert "focusPoint" in source, "Функция фокуса focusPoint отсутствует"


def test_map_search_panel_has_confidence_color():
    source = _read(FRONTEND / "components" / "mapSearchPanel" / "MapSearchPanel.jsx")

    assert "confidenceColor" in source, "Расчёт цвета по confidence отсутствует"
    assert "0.8" in source, "Порог high-confidence не найден"
    assert "0.55" in source, "Порог medium-confidence не найден"
