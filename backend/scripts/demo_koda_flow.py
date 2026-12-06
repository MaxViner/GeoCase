#!/usr/bin/env python3
"""Демонстрация потока Koda Desktop — один вызов, видимый результат.

Использование (backend запущен на 127.0.0.1:8000):

    # 1. Показать payload (без вызова потока)
    python scripts/demo_koda_flow.py --job 7f32c8426951421a8a23ae7fa65b3036 --preview

    # 2. Вызвать поток (без применения к карте)
    python scripts/demo_koda_flow.py --job 7f32c8426951421a8a23ae7fa65b3036

    # 3. Вызвать поток и применить к карте
    python scripts/demo_koda_flow.py --job 7f32c8426951421a8a23ae7fa65b3036 --apply

    # 4. Текстовый прогон (один кадр, агент видит в основном улики)
    python scripts/demo_koda_flow.py --job 7f32c8426951421a8a23ae7fa65b3036 --frames 1

    # 5. Заменить ручные правки, а не дополнять
    python scripts/demo_koda_flow.py --job 7f32c8426951421a8a23ae7fa65b3036 --replace

Демо-сценарий по умолчанию:
  1. Показать статус конфигурации.
  2. Показать payload (preview).
  3. Вызвать поток (apply=false, replace_overrides=false).
  4. Показать последние гипотезы.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

# Windows-консоль в cp1251 роняет print на юникоде.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


def _url(base: str, path: str) -> str:
    base = base.rstrip("/")

    # Router живёт под /api — допускаем base как с префиксом, так и без.
    if not base.endswith("/api"):
        base = f"{base}/api"

    return f"{base}/{path.lstrip('/')}"


def _get(base: str, path: str) -> dict:
    with urllib.request.urlopen(_url(base, path), timeout=10) as r:
        return json.loads(r.read())


def _post(base: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body, ensure_ascii=False).encode() if body else b"{}"
    req = urllib.request.Request(
        _url(base, path), data=data, method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read())


def _print_section(title: str, data: dict) -> None:
    print(f"\n{'=' * 60}")
    print(f"  {title}")
    print(f"{'=' * 60}")
    if isinstance(data, dict):
        for k, v in data.items():
            if k in ("payload", "frames", "geojson", "candidates"):
                continue
            print(f"  {k}: {v}")
    else:
        print(f"  {data}")


def _print_hypotheses(hyps: list) -> None:
    if not hyps:
        print("  Нет гипотез.")
        return
    print(f"  Найдено: {len(hyps)} гипотез\n")
    for i, h in enumerate(hyps, 1):
        label = h.get("label", "?")
        conf = h.get("confidence", 0)
        conf_tone = "green" if conf >= 0.7 else "orange" if conf >= 0.4 else "muted"
        lat = h.get("lat")
        lon = h.get("lon")
        coords = f"{lat:.4f}, {lon:.4f}" if lat and lon else "— (текстовый запрос)"
        group = h.get("group", "")
        reason = h.get("reason", "")
        print(f"  {i}. [{conf:.2f}] {label}  ({group})")
        print(f"     {coords}  |  {reason[:100]}")


def _print_overrides(ov: dict) -> None:
    print("  Overrides:")
    for k, v in ov.items():
        if isinstance(v, list) and len(v) > 3:
            print(f"    {k}: {v[:3]}... (+{len(v)-3})")
        else:
            print(f"    {k}: {v}")


def _write_blocks(base: str, job_id: str) -> None:
    """Сохранить тексты для блоков потока в файлы (копировать без набора).

    system и схема доступны всегда; готовый промпт с данными задания —
    только когда webhook уже прописан в .env.
    """
    out = Path(__file__).resolve().parents[1] / "data" / "koda_flow_blocks"
    out.mkdir(parents=True, exist_ok=True)

    status = _get(base, f"jobs/{job_id}/koda-flow/status")

    (out / "agent_system.txt").write_text(
        status.get("system") or "", encoding="utf-8",
    )

    schema = status.get("schema")

    if isinstance(schema, str):
        (out / "agent_schema.json").write_text(schema, encoding="utf-8")
    else:
        (out / "agent_schema.json").write_text(
            json.dumps(schema, ensure_ascii=False, indent=2), encoding="utf-8",
        )

    print(f"  Блоки сохранены в {out}:")
    print("    agent_system.txt  -> поле «Системный промпт» блока Агент")
    print("    agent_schema.json -> поле «Схема ответа» блока Агент")

    try:
        prompt = _get(base, f"jobs/{job_id}/koda-flow/prompt")
    except urllib.error.HTTPError:
        print("    agent_prompt.txt  -> появится после вставки webhook-адреса")
        return

    (out / "agent_prompt.txt").write_text(
        prompt.get("prompt") or "", encoding="utf-8",
    )
    print("    agent_prompt.txt  -> поле «Промпт» блока Агент")


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Демо Koda Flow — статус, preview, вызов, гипотезы"
    )
    ap.add_argument("--job", help="job_id (по умолчанию: первое из списка)")
    ap.add_argument("--base", default="http://127.0.0.1:8000",
                    help="URL backend (default: http://127.0.0.1:8000)")
    ap.add_argument("--preview", action="store_true",
                    help="Только preview — показать payload без вызова потока")
    ap.add_argument("--apply", action="store_true",
                    help="Применить гипотезы к карте")
    ap.add_argument("--replace", action="store_true",
                    help="Заменить ручные правки, а не дополнять")
    ap.add_argument("--frames", type=int, default=None,
                    help="Кол-во кадров (default: из настроек)")
    ap.add_argument("--base64", action="store_true",
                    help="Передать кадры как base64")
    ap.add_argument("--job-list", action="store_true",
                    help="Показать список заданий и выйти")
    ap.add_argument("--blocks", action="store_true",
                    help="Сохранить тексты для блоков потока в файлы")
    args = ap.parse_args()

    # ── 0. Список заданий ──────────────────────────────────────
    if args.job_list:
        jobs = _get(args.base, "jobs?limit=20")
        for j in jobs:
            name = j.get("name") or j.get("original_name") or ""
            print(f"  {j.get('id')}  {name}  [{j.get('status')}]")
        return

    # ── 0b. Автовыбор job_id ───────────────────────────────────
    job_id = args.job
    if not job_id:
        jobs = _get(args.base, "jobs?limit=5")
        if not jobs:
            print("Нет заданий.", file=sys.stderr)
            sys.exit(1)
        job_id = jobs[0].get("id")
        print(f"[auto] job_id: {job_id}")

    prefix = f"jobs/{job_id}/koda-flow"

    # ── 0c. Тексты для блоков потока ───────────────────────────
    if args.blocks:
        _write_blocks(args.base, job_id)
        return

    # ── 1. Статус ──────────────────────────────────────────────
    status = _get(args.base, prefix + "/status")
    _print_section("1. Статус конфигурации", {
        "configured": status.get("configured"),
        "enabled": status.get("enabled"),
        "webhook_url": status.get("webhook_url", "(пустой)") or "—",
        "token_set": status.get("token_set"),
        "timeout": status.get("timeout"),
        "max_frames": status.get("max_frames"),
        "modes": status.get("modes"),
    })

    if not status.get("configured"):
        print("\n[!]  Поток не настроен: KODA_FLOW_WEBHOOK_URL пуст.")
        print("   Активируй поток в Koda Desktop и вставь адрес в .env.")
        print("   Затем: python scripts/demo_koda_flow.py --job <id> --preview\n")
        return

    # ── 2. Preview ─────────────────────────────────────────────
    body_preview = {"max_frames": args.frames, "include_base64": args.base64}
    preview = _post(args.base, prefix + "/preview", body_preview)
    _print_section("2. Payload (preview)", {
        "frames": len(preview.get("frames", [])),
        "prompt": (preview.get("prompt") or "")[:300],
        "has_schema": "schema" in preview,
    })
    frames = preview.get("frames", [])
    if frames:
        print(f"\n  Кадры ({len(frames)}):")
        for f in frames:
            ts = f.get("timestamp")
            art = (f.get("artifact") or "")[:40]
            url = (f.get("url") or "")[:60]
            print(f"    ts={ts}  artifact={art}")
            if url:
                print(f"      url={url}")

    if args.preview:
        print("\n  (preview — поток не вызван)")
        return

    # ── 3. Вызов потока ────────────────────────────────────────
    body_ask = {
        "max_frames": args.frames,
        "include_base64": args.base64,
        "apply": args.apply,
        "replace_overrides": args.replace,
    }
    print(f"\n  -> Отправка запроса в поток (apply={args.apply})...")
    answer = _post(args.base, prefix, body_ask)
    _print_section("3. Ответ потока", {
        "run_id": answer.get("run_id"),
        "hypotheses": len(answer.get("hypotheses", [])),
        "frames_sent": answer.get("frames_sent"),
        "applied": answer.get("applied"),
        "notes": answer.get("notes"),
        "summary": (answer.get("summary") or "")[:300],
        "conflicts": answer.get("conflicts"),
        "confidence_note": answer.get("confidence_note"),
    })

    _print_hypotheses(answer.get("hypotheses", []))

    _print_overrides(answer.get("overrides", {}))

    if answer.get("geojson"):
        print(f"\n  GeoJSON: {len(answer['geojson'])} объектов")

    if answer.get("candidates"):
        print(f"\n  Кандидаты карты ({len(answer['candidates'])}):")
        for c in answer["candidates"][:5]:
            print(f"    {c.get('label')}  lat={c.get('lat')}  lon={c.get('lon')}")

    print()


if __name__ == "__main__":
    main()
