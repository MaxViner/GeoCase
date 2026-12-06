"""Пересчитать выбранные стадии задания без очереди и без UI.

Запуск из каталога ``backend``::

    .venv\\Scripts\\python.exe scripts\\recompute_stages.py \
        --job ef6a09b52e234759843fa5dbab41f8b8 \
        --stages visual_analysis,location_evidence,summary,map_localization \
        --out job_fixed.json

Пишет копию job.json рядом с оригиналом (по умолчанию
``job_fixed.json``), не трогая исходный файл. Артефакты стадий
сохраняются в новые run-каталоги через StorageService.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    sys.stdout.reconfigure(errors="replace")
    sys.stderr.reconfigure(errors="replace")
except Exception:  # старый / перенаправленный поток
    pass

from app.core.pipeline import STAGES, blocked_by, run_stage  # noqa: E402
from app.storage import StorageService  # noqa: E402


def _order(stages: list[str]) -> list[str]:
    wanted = set(stages)
    return [stage for stage in STAGES if stage in wanted]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", required=True)
    parser.add_argument(
        "--stages",
        required=True,
        help="Через запятую: visual_analysis,location_evidence,...",
    )
    parser.add_argument("--out", default="job_fixed.json")
    parser.add_argument(
        "--in",
        dest="input_name",
        default="job.json",
        help="Имя входного файла задания внутри папки (по умолчанию job.json).",
    )
    parser.add_argument(
        "--no-network",
        action="store_true",
        help="Передать map_localization overrides use_network=False.",
    )
    args = parser.parse_args()

    folder = ROOT / "data" / args.job
    job_path = folder / args.input_name

    if not job_path.is_file():
        raise SystemExit(f"Нет job.json: {job_path}")

    job = json.loads(job_path.read_text(encoding="utf-8"))
    stages = job.setdefault("stages", {})
    options = job.get("options") or {}
    selected = _order([item.strip() for item in args.stages.split(",") if item.strip()])

    if not selected:
        raise SystemExit("Не выбрано ни одной стадии.")

    print(f"Задание: {args.job}")
    print(f"Стадии: {', '.join(selected)}")

    for stage in selected:
        blocked = blocked_by(stages, stage)

        if blocked:
            print(f"[{stage}] пропуск: {blocked}")
            continue

        run_id = f"recompute_{stage}_{int(time.time())}"
        overrides = {"use_network": False} if (
            args.no_network and stage == "map_localization"
        ) else None
        storage = StorageService(folder=folder, run_id=run_id)
        storage.ensure_dirs()

        print(f"[{stage}] старт (run_id={run_id})")
        started = time.perf_counter()

        try:
            result = run_stage(
                stage=stage,
                folder=folder,
                run_id=run_id,
                options=options,
                stages=stages,
                stage_overrides=overrides,
                progress=lambda percent, message=None: print(
                    f"  {stage}: {percent:.0f}% {message or ''}".rstrip()
                ),
            )
        except Exception as error:  # noqa: BLE001
            print(f"[{stage}] ошибка: {error}")
            state = stages.setdefault(stage, {})
            state.update(
                status="failed",
                error=str(error)[:4000],
                result_run_id=None,
            )
            continue

        observations = result.pop("observations", [])
        state = stages.setdefault(stage, {})
        state.update(
            status="completed",
            run_id=run_id,
            result_run_id=run_id,
            result=result,
            observations=observations,
            note=result.get("note"),
            error=None,
        )
        elapsed = time.perf_counter() - started
        print(f"[{stage}] готово за {elapsed:.1f} с")

    out_path = folder / args.out
    out_path.write_text(
        json.dumps(job, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\nЗаписано: {out_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
