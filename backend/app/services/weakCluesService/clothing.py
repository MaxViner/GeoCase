"""5.5 Одежда: метка человека → температурная зона × календарное окно.

Одежда — часы, а не километры: пуховик в кадре означает, что за
окном около нуля, а это для равнинной России шесть-семь месяцев
с года. Зона поэтому широкая (почти вся страна), но временное
окно жёсткое: пересечение с фенологией даёт либо подтверждение
сезона, либо zone_conflict (шуба в июле).

ТЗ §5.5 приёмка: таблица меток заведена; тёплая одежда + дата
исключает противоположный сезон; короткая одежда не даёт
севернее широты зимней изотермы.
"""

from __future__ import annotations

import calendar
import json
from datetime import date
from pathlib import Path

from app.core.zone.schema import band_geometry

_DATA_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "geo" / "clothing_zones.json"
)

_table = None


def _load() -> dict | None:
    global _table

    if _table is not None:
        return _table

    try:
        _table = json.loads(_DATA_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        _table = None

    return _table


def clothing_table() -> dict | None:
    return _load()


def entry_for_label(label: str) -> dict | None:
    """Подпись детектора → запись таблицы одежды."""

    table = _load()

    if not table:
        return None

    key = str(label or "").strip().casefold().replace("_", " ")
    entry_key = table.get("labels", {}).get(key)

    if not entry_key:
        return None

    return (table.get("clothing", {}) or {}).get(entry_key)


def _months_of(window) -> set:
    """month_window ([[m,d],[m,d],...]) → множество месяцев (1..12).

    Пары идут подряд: [старт, финиш, старт, финиш...]; финиш раньше
    старта — заход через новый год.
    """

    months: set[int] = set()
    pairs = [p for p in (window or []) if isinstance(p, (list, tuple)) and p]

    for start, end in zip(pairs[0::2], pairs[1::2]):
        try:
            start_month = int(start[0])
            end_month = int(end[0])
        except (TypeError, ValueError, IndexError):
            continue

        if not 1 <= start_month <= 12 or not 1 <= end_month <= 12:
            continue

        month = start_month

        while True:
            months.add(month)

            if month == end_month:
                break

            month = month % 12 + 1

    return months


def _runs(months: set) -> list:
    """Множество месяцев → непрерывные заходы [start..end].

    Декабрь и январь, стоящие рядом по календарю, склеиваются в один
    заход через конец года: [12, 1].
    """

    if not months:
        return []

    ordered = sorted(months)
    runs: list[list[int]] = [[ordered[0]]]

    for month in ordered[1:]:
        if month == runs[-1][-1] + 1:
            runs[-1].append(month)
        else:
            runs.append([month])

    # Склейка хвоста (…11, 12) с головой (1, …): сезон через новый год.
    if len(runs) > 1 and runs[-1][-1] == 12 and runs[0][0] == 1:
        runs[0] = runs.pop() + runs[0]

    return runs


def _iso(year: int, month: int, day: int) -> str:
    day = min(day, calendar.monthrange(year, month)[1])
    return f"{year:04d}-{month:02d}-{day:02d}"


def _window_from_runs(runs: list, ref: date | None) -> list | None:
    """Каноническое ISO-окно: заход, содержащий ref, иначе самый длинный."""

    if not runs:
        return None

    chosen = runs[0]

    if ref is not None:
        for run in runs:
            wraps = run[0] > run[-1]

            if wraps and (ref.month >= run[0] or ref.month <= run[-1]):
                chosen = run
                break

            if not wraps and run[0] <= ref.month <= run[-1]:
                chosen = run
                break

        else:
            # Съёмка вне всех допустимых заходов: берём самый длинный.
            # Несогласованность отметится отрицательным вкладом
            # времени в резолвере (дата гипотезы вне окна зоны).
            chosen = max(runs, key=len)

    start_month, end_month = chosen[0], chosen[-1]
    year = ref.year if ref is not None else date.today().year

    if end_month < start_month:
        # Wrap: сезон через новый год.
        # Если ref в tail (месяц <= end_month), сезон стартовал в прошлом году.
        if ref is not None and ref.month <= end_month:
            year -= 1
        end_year = year + 1
    else:
        end_year = year

    return [_iso(year, start_month, 1), _iso(end_year, end_month, 31)]


def clothing_zones(labels, created_at=None) -> list[dict]:
    """Список зон по одежде: band-регион × временное окно месяцев.

    По зоне на каждую опознанную метку. Несовместные метки
    (шуба + короткий рукав) дадут непересекающиеся временные
    окна → resolver сгенерирует zone_conflict сам.
    """

    ref = None

    if isinstance(created_at, str):
        try:
            ref = date.fromisoformat(created_at[:10])
        except ValueError:
            ref = None
    elif isinstance(created_at, date):
        ref = created_at

    zones: list[dict] = []
    seen: set[str] = set()

    for label in labels or []:
        entry = entry_for_label(label)

        if entry is None:
            continue

        key = str(label or "").strip().casefold().replace("_", " ")

        if key in seen:
            continue

        seen.add(key)
        geometry = band_geometry(entry.get("region"))

        if not geometry:
            continue

        months = _months_of(entry.get("month_window"))
        time_window = _window_from_runs(_runs(months), ref)

        confidence = float(entry.get("confidence") or 0.4)

        if ref is not None and months and ref.month not in months:
            # Съёмка «вне сезона» одежды: канал всё ещё что-то говорит
            # (архив, монтаж, южное полушарие), но вполовину тише.
            confidence *= 0.6

        notes = entry.get("notes") or entry.get("temp") or ""

        if ref is not None and months:
            notes += (
                "; сезон согласован с датой"
                if ref.month in months
                else "; сезон НЕ согласован с датой съёмки"
            )

        zones.append({
            "kind": "band",
            "geometry": geometry,
            "time_window": time_window,
            "confidence": round(confidence, 2),
            "source_table": f"clothing_zones:{key}",
            "hard": False,
            "label": f"Одежда: {entry.get('label_ru', key)}"
            + (f" ({entry['temp']})" if entry.get("temp") else ""),
            "implies": {
                "region": entry.get("region"),
                "months": sorted(months) or None,
                "notes": notes.strip("; "),
            },
        })

    return zones


__all__ = ["clothing_table", "entry_for_label", "clothing_zones"]
