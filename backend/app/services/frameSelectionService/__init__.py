"""Автоматический отбор кадров для визуального анализа.

Пайплайн стадии: screening → scoring → clustering → selector.
Скрининг дешёвый (низкий FPS, уменьшенное разрешение), тяжёлые
модели работают только по отобранным кадрам в полном разрешении.
"""

from app.services.frameSelectionService.stage import extract_frame_selection

__all__ = ["extract_frame_selection"]
