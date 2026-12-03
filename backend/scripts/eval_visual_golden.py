"""Оценка визуальных улик по ручному эталону.

Запуск из каталога ``backend``::

    .venv\\Scripts\\python.exe scripts\\eval_visual_golden.py \
        --job bef4e3c393d24bdcae596a32f2de1dae \
        --golden tests\\golden\\5mp4_golden.json

Скрипт читает job.json, берёт ``summary.main_clues`` (или все
``location_clues``), строки отбраковки из ``visual_analysis`` и
печатает полноту/точность по эталону. Рядом с job.json пишется
``visual_golden_report.json``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


from app.services.visualAnalysisService.golden import (  # noqa: E402
    evaluate_golden,
    format_report,
    load_golden,
)


def _load_job(folder: Path) -> dict:
    path = folder / "job.json"

    if not path.is_file():
        raise SystemExit(f"Нет job.json: {path}")

    return json.loads(path.read_text(encoding="utf-8"))


def _clues(job: dict) -> tuple[list[dict], list[dict]]:
    stages = job.get("stages") or {}
    summary = (stages.get("summary") or {}).get("result") or {}
    visual = (stages.get("visual_analysis") or {}).get("result") or {}

    clues = summary.get("main_clues")

    if not clues:
        clues = summary.get("location_clues") or []

    rejected = visual.get("clue_rejections") or summary.get("rejected_clues") or []

    return list(clues), list(rejected)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", required=True, help="ID задания")
    parser.add_argument(
        "--golden",
        default="tests/golden/5mp4_golden.json",
        help="Путь к эталону",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Записать visual_golden_report.json рядом с job.json",
    )
    args = parser.parse_args()

    folder = ROOT / "data" / args.job
    job = _load_job(folder)
    golden_path = Path(args.golden)

    if not golden_path.is_absolute():
        golden_path = ROOT / golden_path

    golden = load_golden(golden_path)
    clues, rejected = _clues(job)
    result = evaluate_golden(clues, golden, rejected)

    text = format_report(result)
    print(text)

    if args.write:
        report_path = folder / "visual_golden_report.json"
        report_path.write_text(
            json.dumps(result, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"\nОтчёт записан: {report_path}")

    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
