"""Рендер «Выводов»: гипотеза, уверенность, проверки.

Никаких дисклеймеров «это не адрес». Ограничения честно живут в
confidence, contradict и missing, а текст отвечает на вопрос
«куда смотреть дальше и что проверить».
"""

from __future__ import annotations


def _percent(value) -> str:
    try:
        number = float(value)

    except (TypeError, ValueError):
        return "—"

    return f"{round(number * 100)}%"


def _bullet(items, empty: str) -> str:
    if not items:
        return empty

    return "; ".join(str(item) for item in items)


def _confidence(value) -> str:
    text = _percent(value)

    try:
        number = float(value)
    except (TypeError, ValueError):
        return text

    if number > 0.95:
        return f"{text} (насыщение; не вероятность адреса)"

    return text


def render_hypothesis(hypothesis: dict, index: int) -> str:
    statement = hypothesis.get("statement") or "Гипотеза без формулировки"
    confidence = _confidence(hypothesis.get("confidence"))
    support = hypothesis.get("support") or []
    contradict = hypothesis.get("contradict") or []
    conflicts = hypothesis.get("conflicts") or []
    missing = hypothesis.get("missing") or []
    next_check = hypothesis.get("next_check") or "сверить с картой"
    band_label = hypothesis.get("band_label")
    manual = " (ручная улика)" if hypothesis.get("manual") else ""

    support_text = _bullet(
        support,
        "априор региона, сезона и контекста",
    )
    lines = [
        (
            f"{index}. [{confidence} — оценка уверенности движка] "
            f"{statement}{manual}"
        ),
        f"   Подтверждает: {support_text}",
    ]

    if band_label:
        lines.append(f"   Полоса: {band_label}")

    if contradict:
        lines.append(f"   Противоречит: {_bullet(contradict, '—')}")

    for conflict in conflicts:
        kind = conflict.get("kind")
        prefix = {
            "meta_vs_scene": "Конфликт (мета vs сцена)",
            "scene_vs_scene": "Конфликт (сцена vs сцена)",
        }.get(kind, "Конфликт")
        message = str(conflict.get("message") or "").strip()
        lines.append(
            f"   {prefix}: "
            f"{conflict.get('support', '—')} против "
            f"{conflict.get('contradict', '—')}"
            + (f" — {message}" if message else "")
        )

    if missing:
        lines.append(f"   Не хватает: {', '.join(missing)}")

    lines.append(f"   Проверка: {next_check}")

    return "\n".join(lines)


def conclusion_lines(result: dict) -> list[str]:
    hypotheses = result.get("hypotheses") or []
    lines = []

    band = result.get("band") or {}

    if band.get("label"):
        lines.append(f"Полоса широт: {band['label']}")

    date_window = result.get("date_window")

    if isinstance(date_window, (list, tuple)) and len(date_window) >= 2:
        lines.append(
            f"Окно даты съёмки: {date_window[0]}…{date_window[1]}"
        )

    for index, hypothesis in enumerate(hypotheses, start=1):
        lines.append(render_hypothesis(hypothesis, index))

    rationale = result.get("no_data_rationale")

    if rationale:
        lines.append(f"Основание: {rationale}")

    narrowing = result.get("narrowing_note")

    if narrowing:
        lines.append(f"Сужение: {narrowing}")

    for item in result.get("rejected_places") or []:
        text = item.get("text") if isinstance(item, dict) else item
        reason = (
            item.get("reason")
            if isinstance(item, dict)
            else "не резолвится на карте"
        )
        lines.append(
            f"Отбраковано: фантом „{text}“ (не резолвится на карте; {reason})"
        )

    for item in result.get("rejected_sounds") or []:
        if isinstance(item, dict):
            label = item.get("label_ru") or item.get("label") or "звук"
            seconds = item.get("total_seconds")
            confidence = item.get("max_confidence")
            reason = item.get("reason") or "ниже порога"
            measured = []

            if seconds is not None:
                measured.append(f"{seconds:g} с")

            if confidence is not None:
                measured.append(f"{round(float(confidence) * 100)}%")

            suffix = (
                f" ({', '.join(measured)})" if measured else ""
            )
            lines.append(
                f"Отбраковано звуком: „{label}“{suffix} — {reason}"
            )

    return lines


def render(result: dict) -> str:
    """Собрать связный блок «Выводы» из JSON движка."""

    lines = conclusion_lines(result)

    if not lines:
        # Запрещённое состояние: движок обязан вернуть гипотезу.
        return (
            "Выводы: гипотеза не сформирована — это ошибка движка, "
            "а не отсутствие данных."
        )

    header = "Выводы (по убыванию уверенности):"

    return "\n".join([header, *lines])


__all__ = ["conclusion_lines", "render", "render_hypothesis"]
