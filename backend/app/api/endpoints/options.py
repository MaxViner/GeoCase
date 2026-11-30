"""Схема параметров анализа для интерфейса.

Фронтенд не хранит ручной список чекбоксов: он получает типы,
default'ы, диапазоны, зависимости и подписи отсюда и рендерит форму.
Так чекбокс без обработчика в бэкенде становится невозможным.
"""

from fastapi import APIRouter

from app.parameters import schema


router = APIRouter(prefix="/api/options")


@router.get("")
def option_schema():
    return schema()
