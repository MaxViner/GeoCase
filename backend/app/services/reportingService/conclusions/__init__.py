"""Рендер отчётов: «Выводы» вместо дисклеймеров."""

from backend.app.services.reportingService.conclusions.conclusions import (
    conclusion_lines,
    render,
    render_hypothesis,
)

__all__ = ["conclusion_lines", "render", "render_hypothesis"]
