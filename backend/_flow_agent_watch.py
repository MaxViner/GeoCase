"""Смотрим, какой процесс реально запускает агентный блок потока.

Шлём запрос на webhook и каждые 0.5 с снимаем командные строки новых
процессов: видно бинарь, аргументы и режим, в котором Desktop поднимает
агента. Это единственный способ понять, почему шаг завершается кодом 1.
"""

import base64
import json
import subprocess
import threading
import time
import urllib.request

URL = "http://127.0.0.1:47801/webhook/d83e0259-c126-4802-a2b3-466d2e35b955/event"

BODY = json.dumps(
    {
        "job_id": "watch",
        "description": "тест: трасса, лес, км-столб 45",
        "evidence": {"road": "Р-132", "post_km": 45},
        "frames": [],
        "frame_count": 0,
    },
    ensure_ascii=False,
).encode("utf-8")

PS = (
    "Get-CimInstance Win32_Process -Filter \"Name='node.exe' or "
    "Name='python.exe'\" | Select-Object ProcessId,CommandLine "
    "| ConvertTo-Json -Compress"
)


def snapshot() -> list:
    try:
        out = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                PS,
            ],
            capture_output=True,
            timeout=25,
            text=True,
            encoding="utf-8",
            errors="replace",
        ).stdout
        data = json.loads(out or "[]")
    except Exception as error:  # noqa: BLE001
        return [{"error": str(error)[:120]}]

    if isinstance(data, dict):
        data = [data]

    return data if isinstance(data, list) else []


seen = set()
stop = threading.Event()


def watch() -> None:
    while not stop.is_set():
        for proc in snapshot():
            cmd = str(proc.get("CommandLine") or "")
            pid = proc.get("ProcessId")

            if not cmd or pid in seen:
                continue

            if "koda" not in cmd.lower():
                continue

            seen.add(pid)
            print(f"[new pid {pid}] {cmd[:700]}", flush=True)

        time.sleep(0.6)


thread = threading.Thread(target=watch, daemon=True)
thread.start()

request = urllib.request.Request(
    URL,
    data=BODY,
    method="POST",
    headers={"Content-Type": "application/json"},
)

started = time.time()

try:
    with urllib.request.urlopen(request, timeout=90) as response:
        raw = response.read().decode("utf-8", "replace")
        print(
            f"\nHTTP {response.status} за {time.time() - started:.1f} с:",
            raw[:600],
            flush=True,
        )
except Exception as error:  # noqa: BLE001
    print(f"\nзапрос завершился ошибкой: {error}", flush=True)

time.sleep(6)
stop.set()
print("\nвсего уникальных процессов с koda:", len(seen))
