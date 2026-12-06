#!/usr/bin/env python3
"""Сквозная проверка цепочки потока без Koda Desktop.

Поднимает локальную заглушку webhook, собирает реальный payload
задания, отправляет его, разбирает ответ и маппит в overrides
формы карты. Показывает, что наш код жив, и остаётся проверить
только сам поток в Koda Desktop.

    cd backend
    python scripts/check_koda_flow_chain.py --job 7f32c8426951421a8a23ae7fa65b3036

Заглушка отвечает фиктивными гипотезами, карта не меняется:
маппинг показывается только на экране.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

# Запуск без PYTHONPATH: кладём backend/ в sys.path сами.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Windows-консоль в cp1251 роняет print на юникоде.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

# Адрес заглушки должен быть виден клиенту до первого вызова.
MOCK_HOST = "127.0.0.1"
MOCK_PORT = 8765

os.environ["KODA_FLOW_WEBHOOK_URL"] = (
    f"http://{MOCK_HOST}:{MOCK_PORT}/inbound/mock"
)
os.environ.pop("KODA_FLOW_TOKEN", None)

from app.core.jobs import load_job  # noqa: E402
from app.services.aiService.kodaFlow import client  # noqa: E402
from app.services.aiService.kodaFlow.mapper import map_answer  # noqa: E402
from app.services.aiService.kodaFlow.service import (  # noqa: E402
    build_job_payload,
)


# Фиктивный ответ потока: точка с координатами, текстовая гипотеза
# и регион — покрывают все ветки маппера.
MOCK_ANSWER = {
    "hypotheses": [
        {
            "label": "г. Западное, указатель 12 км",
            "lat": 55.4210,
            "lon": 56.1020,
            "radius_km": 3.0,
            "precision": "city",
            "confidence": 0.72,
            "group": "toponym",
            "reason": "Дорожный указатель читается в кадре 3",
            "next_check": "Сверить развязку на OSM",
        },
        {
            "label": "с. Ивановка",
            "lat": None,
            "lon": None,
            "confidence": 0.45,
            "group": "geo",
            "reason": "Упоминание в речи на 01:20",
        },
    ],
    "region_query": "Свердловская область",
    "country": "RU",
    "landscape": ["forest", "road"],
    "summary": "Лесная дорога, указатель на Западное, релика Р-105.",
    "search_queries": ["Западное указатель 12 км", "Р-105 километровый столб"],
    "conflicts": ["Речь про лето, на кадрах поздняя весна"],
    "confidence_note": "Координаты — догадка модели, требуют проверки.",
}


class _Handler(BaseHTTPRequestHandler):
    """Заглушка webhook: показывает, что реально пришло из backend."""

    received: dict = {}

    def do_POST(self):  # noqa: N802 - имя по протоколу BaseHTTPRequestHandler
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)

        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            payload = {"_raw": body[:200].decode("utf-8", "replace")}

        _Handler.received = payload

        auth = self.headers.get("Authorization") or "(нет)"
        print(f"  [mock] POST {self.path}  Authorization: {auth}")
        print(
            f"  [mock] кадров: {payload.get('frame_count')}, "
            f"описание: {len(str(payload.get('description') or ''))} симв."
        )

        answer = json.dumps(MOCK_ANSWER, ensure_ascii=False).encode("utf-8")

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    def log_message(self, *args):  # глушим штатный шум access-лога
        return


def main() -> None:
    ap = argparse.ArgumentParser(description="Проверка цепочки потока")
    ap.add_argument("--job", required=True, help="job_id")
    ap.add_argument("--frames", type=int, default=3, help="сколько кадров")
    args = ap.parse_args()

    server = HTTPServer((MOCK_HOST, MOCK_PORT), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"Заглушка потока: http://{MOCK_HOST}:{MOCK_PORT}/inbound/mock\n")

    try:
        job = load_job(args.job)
        print(f"1. Задание: {job['id']}  статус: {job.get('status')}")

        built = build_job_payload(args.job, max_frames=args.frames)
        payload = built["payload"]

        print(f"2. Payload собран:")
        print(f"   кадров: {payload['frame_count']}")
        print(f"   описание: {len(payload['description'])} символов")
        print(f"   улики: {sorted(payload['evidence'].keys())}")
        print(f"   промпт: {len(built['prompt'])} символов")

        for frame in payload["frames"]:
            print(
                f"   кадр {frame['index']}: t={frame['timestamp']} "
                f"url={'есть' if frame['url'] else 'нет'} "
                f"path={'есть' if frame['path'] else 'нет'}"
            )

        print("\n3. Отправка в заглушку...")
        answer = client.send_request(payload)

        print("\n4. Ответ разобран, маппим в overrides...")
        mapped = map_answer(answer)

        print(f"\n   Гипотезы: {len(mapped['hypotheses'])}")
        for h in mapped["hypotheses"]:
            coords = h.get("lat"), h.get("lon")
            where = (
                f"{coords[0]:.4f}, {coords[1]:.4f}"
                if coords[0] is not None and coords[1] is not None
                else "текстовый запрос (геокодирует Nominatim)"
            )
            print(
                f"     [{h.get('confidence'):.2f}] {h.get('label')} — {where}"
                f"  validation={h.get('validation')}"
            )

        print("\n   Overrides для формы карты:")
        for key, value in mapped["overrides"].items():
            print(f"     {key}: {value}")

        print("\n5. Цепочка работает: payload -> webhook -> ответ -> overrides.")
        print("   Карта НЕ менялась: маппинг показан только на экране.")

    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
