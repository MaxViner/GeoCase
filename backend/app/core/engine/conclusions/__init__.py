"""Рендер отчётов: «Выводы» вместо дисклеймеров."""

from app.core.engine.conclusions.conclusions import (
    conclusion_lines,
    render,
    render_hypothesis,
)

__all__ = ["conclusion_lines", "render", "render_hypothesis"]
