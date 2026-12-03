"""Сравнение визуальных улик с ручным эталоном (ТЗ 3 и 5.7).

Эталон — JSON с двумя списками: ``must_detect`` (что в ролике
действительно есть) и ``must_not_detect`` (фантомы, которых нет).
Метрика взвешена в пользу полноты: пропуск сильной улики штрафуется
жёстче, чем лишняя слабая, чтобы модель не училась молчать.
"""

from __future__ import annotations

import json
from pathlib import Path


# Ключевые слова эталонной улики → признаки в тексте улики.
EVIDENCE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "река": ("river", "water", "вод", "рек", "ручей"),
    "берёза": ("birch", "берёз", "береза"),
    "хвойные": ("conifer", "хвойн", "ель", "сосн"),
    "трава": ("grass", "трав"),
    "автомобиль": ("car", "автомобил", "транспорт"),
    "тропинка": ("path", "тропин", "колея"),
}

# Фантомы эталона → признаки, по которым их можно узнать.
PHANTOM_KEYWORDS: dict[str, tuple[str, ...]] = {
    "здание": ("building", "здани", "строен", "wall", "стен"),
    "опора ЛЭП": ("utility pole", "metal utility pole", "опора", "лэп", "pole"),
    "заброшенное поселение": (
        "abandoned village",
        "settlement",
        "посел",
        "деревн",
    ),
    "дом с мезонином": ("mezzanine", "мезонин"),
    "столб ограды": ("fence post", "столб ограды", "collapsed fence"),
    "каменная дорожка": ("stone path", "каменн"),
}


def _norm(value: object) -> str:
    return str(value or "").casefold()


def clue_text(clue: dict) -> str:
    """Склеить все текстовые поля улики для сопоставления."""

    return " ".join(
        _norm(clue.get(field))
        for field in (
            "label",
            "label_ru",
            "description",
            "type",
        )
    )


def _evidence_key(evidence: str) -> str | None:
    text = _norm(evidence)

    for key in EVIDENCE_KEYWORDS:
        if key in text:
            return key

    return None


def matches_evidence(evidence: str, clue: dict) -> bool:
    """Подходит ли улика под эталонную формулировку."""

    text = clue_text(clue)
    key = _evidence_key(evidence)

    if key:
        return any(
            keyword in text
            for keyword in EVIDENCE_KEYWORDS[key]
        )

    words = [
        word
        for word in _norm(evidence).replace("(", " ").replace(")", " ").split()
        if len(word) >= 4
    ]

    return bool(words) and any(word in text for word in words)


def matches_phantom(phantom: str, clue: dict) -> bool:
    """Похожа ли улика на фантом из must_not_detect."""

    text = clue_text(clue)
    key = None

    for candidate in PHANTOM_KEYWORDS:
        if _norm(candidate) in _norm(phantom) or _norm(phantom) in _norm(candidate):
            key = candidate
            break

    if key:
        return any(
            keyword in text
            for keyword in PHANTOM_KEYWORDS[key]
        )

    words = [
        word
        for word in _norm(phantom).split()
        if len(word) >= 4
    ]

    return bool(words) and all(word in text for word in words)


def evaluate_golden(
    clues: list[dict],
    golden: dict,
    rejected: list[dict] | None = None,
) -> dict:
    """Посчитать полноту, точность и фантомы по эталону."""

    must_detect = golden.get("must_detect") or []
    must_not = golden.get("must_not_detect") or []

    main = [
        clue
        for clue in clues
        if clue.get("resolvable", True)
    ]

    matched_detect: list[dict] = []
    missing: list[dict] = []

    for item in must_detect:
        evidence = item.get("evidence") or ""
        found = next(
            (
                clue
                for clue in main
                if matches_evidence(evidence, clue)
            ),
            None,
        )

        if found is None:
            missing.append(item)
        else:
            matched_detect.append({
                "evidence": evidence,
                "timecodes": item.get("timecodes") or [],
                "clue": found.get("label_ru") or found.get("label"),
                "clue_timestamps": found.get("timestamps") or [],
            })

    phantom_hits: list[dict] = []

    for phantom in must_not:
        for clue in main:
            if matches_phantom(phantom, clue):
                phantom_hits.append({
                    "phantom": phantom,
                    "clue": clue.get("label_ru") or clue.get("label"),
                    "timestamps": clue.get("timestamps") or [],
                })

    matched_clue_ids = {
        id(clue)
        for item in matched_detect
        for clue in main
        if matches_evidence(item["evidence"], clue)
    }

    detected_total = len(main)
    matched_total = len(matched_clue_ids)
    precision = (
        round(matched_total / detected_total, 3)
        if detected_total
        else 1.0
    )
    recall = (
        round(len(matched_detect) / len(must_detect), 3)
        if must_detect
        else 1.0
    )

    # Полнота весит больше: пропуск реки/машины дороже лишней
    # слабой текстуры (ТЗ 5.7).
    weighted = round(0.7 * recall + 0.3 * precision, 3)

    rejection_lines = [
        (
            f"{item.get('label_ru') or item.get('label')}"
            f" ({float(item['timestamp']):.1f} с): {item.get('reason')}"
            if item.get("timestamp") is not None
            else f"{item.get('label_ru') or item.get('label')}: "
            f"{item.get('reason')}"
        )
        for item in (rejected or [])
    ]

    return {
        "video": golden.get("video"),
        "must_detect_total": len(must_detect),
        "must_detect_found": len(matched_detect),
        "must_detect_missing": missing,
        "matched": matched_detect,
        "phantom_total": len(must_not),
        "phantom_hits": phantom_hits,
        "detected_total": detected_total,
        "detected_matched": matched_total,
        "precision": precision,
        "recall": recall,
        "weighted_score": weighted,
        "passed": recall >= 1.0 and not phantom_hits,
        "rejection_lines": rejection_lines[:32],
        "rejection_count": len(rejection_lines),
    }


def load_golden(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def format_report(result: dict) -> str:
    """Короткий текстовый отчёт для консоли и файла."""

    lines = [
        f"Эталон: {result.get('video')}",
        (
            f"Полнота: {result['recall']:.0%} "
            f"({result['must_detect_found']} из "
            f"{result['must_detect_total']})"
        ),
        (
            f"Точность: {result['precision']:.0%} "
            f"({result['detected_matched']} из "
            f"{result['detected_total']} улик совпали с эталоном)"
        ),
        f"Взвешенная оценка (0.7·полнота + 0.3·точность): "
        f"{result['weighted_score']:.3f}",
        (
            "Фантомы в главных зацепках: "
            f"{len(result['phantom_hits'])}"
        ),
        f"Итог: {'ПРОЙДЕНО' if result['passed'] else 'НЕ ПРОЙДЕНО'}",
    ]

    if result["must_detect_missing"]:
        lines.append("Не найдены:")
        lines.extend(
            f"  - {item.get('evidence')}"
            for item in result["must_detect_missing"]
        )

    if result["phantom_hits"]:
        lines.append("Фантомы:")
        lines.extend(
            f"  - {item['phantom']}: {item['clue']}"
            for item in result["phantom_hits"]
        )

    if result.get("rejection_lines"):
        lines.append("Строки отбраковки:")
        lines.extend(
            f"  - {line}"
            for line in result["rejection_lines"]
        )

    return "\n".join(lines)


__all__ = [
    "evaluate_golden",
    "format_report",
    "load_golden",
    "matches_evidence",
    "matches_phantom",
]
