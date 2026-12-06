"""Рендер «Выводов»: гипотеза, уверенность, проверки.

Никаких дисклеймеров «это не адрес». Ограничения честно живут в
confidence, contradict и missing, а текст отвечает на вопрос
«куда смотреть дальше и что проверить».
"""

from __future__ import annotations


def _anchor_audit_lines(audit: dict) -> list[str]:
    """Вердикт, точность и методика поиска из аудита якорей."""

    lines = []

    verdict = audit.get("verdict")

    if verdict:
        lines.append(verdict)

    precision = audit.get("precision")

    if precision:
        label = audit.get("precision_label") or ""
        note = audit.get("precision_note") or ""
        detail = f"{label}." if label else ""

        if note:
            detail += f" {note}."

        lines.append(f"Достижимая точность: {precision} — {detail}")

    for item in audit.get("next_best_input") or []:
        ask = item.get("ask")
        why = item.get("why")
        strength = item.get("strength", "")
        prefix = "Решающий:" if strength == "decisive" else "Что усилит вывод:"
        lines.append(f"{prefix} {ask}" + (f" — {why}" if why else ""))

    return lines


def _archetype_methodology(archetype: dict) -> list[str]:
    """Признаки, источники и проверка для архетипа."""

    lines = []
    signs = archetype.get("signs")

    if isinstance(signs, list) and signs:
        lines.append(f"   Признаки: {'; '.join(str(s) for s in signs)}")

    sources = archetype.get("sources")

    if sources:
        lines.append(f"   Источники: {sources}")

    check = archetype.get("check")

    if check:
        lines.append(f"   Проверка: {check}")

    return lines


def _region_priorities(note: dict) -> list[str]:
    """Приоритет районов проверки."""

    if not note or not note.get("applies"):
        return []

    lines = ["Приоритет районов проверки:"]

    for tier in ("A", "B", "C"):
        items = note.get("regions", {}).get(tier)

        if items:
            names = ", ".join(item.get("name", "") for item in items)
            lines.append(f"   {tier}: {names}")

    return lines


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
    next_check = hypothesis.get("next_check") or "сверить с картой"
    band_label = hypothesis.get("band_label")
    manual = " (ручная улика)" if hypothesis.get("manual") else ""

    support_text = _bullet(
        support,
        "априор региона и контекста",
    )
    lines = [
        (
            f"{index}. [{confidence} — оценка уверенности движка] "
            f"{statement}{manual}"
        ),
        f"   Подтверждает: {support_text}",
    ]

    if band_label:
        lines.append(f"   Район: {band_label}")

    geometry_text = hypothesis.get("geometry_text")

    if geometry_text:
        lines.append(f"   Геометрия места: {geometry_text}")

    archetype = hypothesis.get("archetype") or {}

    if archetype:
        lines.extend(_archetype_methodology(archetype))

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

    lines.append(f"   Проверка: {next_check}")

    return "\n".join(lines)


def _zone_lines(zone: dict) -> list[str]:
    """Строки пересечения зон и отбраковки (TZ_ZONE_CHANNELS §1-2)."""

    if not isinstance(zone, dict):
        return []

    lines: list[str] = []
    area = zone.get("zone_area_km2")

    if area is not None:
        try:
            area_text = f"{float(area):.0f} км²"
        except (TypeError, ValueError):
            area_text = f"{area} км²"

        prior = zone.get("prior_zone_area_km2")
        prior_text = None

        if prior is not None:
            try:
                prior_text = f"{float(prior):.0f} км²"
            except (TypeError, ValueError):
                prior_text = f"{prior} км²"

        if zone.get("zone_narrowed"):
            text = f"Пересечение зон: {area_text}"

            if prior_text:
                text += f" (априор {prior_text})"

            text += f"; активных зон: {zone.get('zone_active') or 0}"
            lines.append(text)
        else:
            text = f"Зона не сужена: пересечение {area_text}"

            if prior_text:
                text += f" не меньше априора {prior_text}"

            text += f"; активных зон: {zone.get('zone_active') or 0}"
            lines.append(text)

    for item in zone.get("zone_rejections") or []:
        if not isinstance(item, dict):
            continue

        sources = [
            str(source) for source in (item.get("sources") or [])
            if source
        ]
        message = str(item.get("message") or "зона не заведена")
        suffix = f" ({', '.join(sources[:4])})" if sources else ""
        lines.append(f"Отбраковано зон: {message}{suffix}")

    return lines


def conclusion_lines(result: dict) -> list[str]:
    hypotheses = result.get("hypotheses") or []
    lines = []

    # Блок аудита якорей: вердикт, точность, что доснять.
    audit = result.get("anchor_audit") or {}
    audit_lines = _anchor_audit_lines(audit)

    if audit_lines:
        lines.extend(audit_lines)
        lines.append("")

    has_direct = any(
        item.get("hard_evidence") for item in hypotheses
    )

    # Если есть якорь-вердикт, generic-строка не нужна — он уже
    # сказал можно или нельзя дать координату.
    if not has_direct and not audit_lines:
        lines.append(
            "Точные координаты по этим кадрам не определяются: нет GPS, "
            "читаемого адреса или уникального ориентира. Ниже — район "
            "поиска и проверяемые версии."
        )

    band = result.get("band") or {}

    if band.get("label"):
        lines.append(f"Район поиска: {band['label']}")

    date_window = result.get("date_window")

    if isinstance(date_window, (list, tuple)) and len(date_window) >= 2:
        lines.append(
            f"Окно даты съёмки: {date_window[0]}…{date_window[1]}"
        )

    zone_lines = _zone_lines(result.get("zone") or {})

    if zone_lines:
        lines.extend(zone_lines)
        lines.append("")

    # Приоритеты районов (когда есть архетипы-кандидаты).
    priorities = result.get("region_priorities") or {}
    priority_lines = _region_priorities(priorities)

    if priority_lines:
        lines.extend(priority_lines)
        lines.append("")

    for index, hypothesis in enumerate(hypotheses, start=1):
        lines.append(render_hypothesis(hypothesis, index))
        lines.append("")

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
