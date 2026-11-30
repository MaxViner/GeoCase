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


def render_hypothesis(hypothesis: dict, index: int) -> str:
    statement = hypothesis.get("statement") or "Гипотеза без формулировки"
    confidence = _percent(hypothesis.get("confidence"))
    support = hypothesis.get("support") or []
    contradict = hypothesis.get("contradict") or []
    conflicts = hypothesis.get("conflicts") or []
    missing = hypothesis.get("missing") or []
    next_check = hypothesis.get("next_check") or "сверить с картой"

    support_text = _bullet(
        support,
        "априор региона, сезона и контекста",
    )
    lines = [
        (
            f"{index}. [{confidence} — оценка уверенности движка] "
            f"{statement}"
        ),
        f"   Подтверждает: {support_text}",
    ]

    if contradict:
        lines.append(f"   Противоречит: {_bullet(contradict, '—')}")

    for conflict in conflicts:
        lines.append(
            "   Конфликт: "
            f"{conflict.get('support', '—')} против "
            f"{conflict.get('contradict', '—')}"
        )

    if missing:
        lines.append(f"   Не хватает: {', '.join(missing)}")

    lines.append(f"   Проверка: {next_check}")

    return "\n".join(lines)


def conclusion_lines(result: dict) -> list[str]:
    hypotheses = result.get("hypotheses") or []
    lines = []

    for index, hypothesis in enumerate(hypotheses, start=1):
        lines.append(render_hypothesis(hypothesis, index))

    rationale = result.get("no_data_rationale")

    if rationale:
        lines.append(f"Основание: {rationale}")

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
