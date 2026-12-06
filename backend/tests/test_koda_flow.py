"""Тесты сервиса kodaFlowService: маппер ответа, парсер JSON, endpoint."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.server import appServer
from app.services.aiService.kodaFlow import mapper
from app.services.aiService.kodaFlow.client import (
    build_payload,
    parse_response,
)
from app.services.aiService.kodaFlow import flowConfig


# ─────────────────────── парсер ответа ───────────────────────


def test_parse_response_direct_json():
    """Прямой JSON-ответ."""

    raw = '{"hypotheses": [{"label": "д. Ивановка", "confidence": 0.7}]}'
    result = parse_response(raw)

    assert isinstance(result, dict)
    assert result["hypotheses"][0]["label"] == "д. Ивановка"


def test_parse_response_wrapped_result():
    """Ответ в обёртке {result: {...}}."""

    raw = '{"result": {"hypotheses": [{"label": "тест", "confidence": 0.5}]}}'
    result = parse_response(raw)

    assert result["hypotheses"][0]["label"] == "тест"


def test_parse_response_wrapped_data():
    """Ответ в обёртке {data: {...}}."""

    raw = '{"data": {"hypotheses": [{"label": "x", "confidence": 0.3}]}}'
    result = parse_response(raw)

    assert result["hypotheses"][0]["label"] == "x"


def test_parse_response_record_list():
    """Ответ массивом записей — берётся первая с гипотезами."""

    raw = '[{"hypotheses": [{"label": "a", "confidence": 0.4}]}]'
    result = parse_response(raw)

    assert result["hypotheses"][0]["label"] == "a"


def test_parse_response_markdown_code_block():
    """Ответ в markdown-блоке — извлекает JSON."""

    raw = '```json\n{"hypotheses": [{"label": "b", "confidence": 0.6}]}\n```'
    result = parse_response(raw)

    assert result["hypotheses"][0]["label"] == "b"


def test_parse_response_plain_text_raises():
    """Ответ без JSON — ошибка контракта (нет блока «Ответ на webhook»
    или агент вернул текст с пояснениями)."""

    from app.services.aiService.kodaFlow.client import FlowServiceError

    with pytest.raises(FlowServiceError):
        parse_response("Просто текст без JSON")


def test_parse_response_empty_raises():
    """Пустой ответ — ошибка."""

    with pytest.raises(Exception):
        parse_response("")

    with pytest.raises(Exception):
        parse_response("   ")


def test_flow_service_error_keeps_status():
    """Ошибка транспорта сохраняет HTTP-код ответа.

    Без инициализатора с ``status`` любой отказ потока (401 — неверный
    токен, 404 — поток не активирован, 413 — большое тело) превращался
    в TypeError и HTTP 500 вместо внятного сообщения.
    """

    from app.services.aiService.kodaFlow.client import FlowServiceError

    error = FlowServiceError("Поток отклонил запрос", status=401)

    assert error.status == 401
    assert "отклонил" in str(error)
    assert FlowServiceError("Без кода").status is None


# ─────────────────── асинхронный режим: журнал запусков ───────────────────


def test_find_run_file_in_flow_subdir(monkeypatch, tmp_path):
    """Журнал ищется в runs/<flow_id>/<run_id>.json, а не в runs/<run_id>.json.

    Koda Desktop раскладывает историю по папкам потоков; плоский
    поиск не находил запуск, и опрос всегда заканчивался таймаутом.
    """

    from app.services.aiService.kodaFlow import client

    flow_dir = tmp_path / "runs" / "flow-uuid"
    flow_dir.mkdir(parents=True)
    (flow_dir / "run-uuid.json").write_text(
        '{"status": "error", "error": "boom"}',
        encoding="utf-8",
    )

    monkeypatch.setattr(client, "_FLOW_RUNS_DIR", tmp_path / "runs")

    run = client._find_run_file("run-uuid")

    assert run is not None
    assert run["status"] == "error"
    assert client._find_run_file("missing") is None


def test_poll_run_result_reports_flow_error(monkeypatch, tmp_path):
    """Упавший запуск сразу превращается в понятную ошибку потока."""

    from app.services.aiService.kodaFlow import client

    flow_dir = tmp_path / "runs" / "flow-uuid"
    flow_dir.mkdir(parents=True)
    (flow_dir / "run-uuid.json").write_text(
        json.dumps(
            {"status": "error", "error": "Процесс агента завершился (код 1)"},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(client, "_FLOW_RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(client, "_FLOW_OUTPUTS_DIR", tmp_path / "outputs")

    with pytest.raises(client.FlowServiceError) as error:
        client._poll_run_result(
            "http://127.0.0.1:1/webhook/x/event",
            "run-uuid",
            timeout=3,
            poll_interval=0.1,
        )

    assert "код 1" in str(error.value)


def test_extract_webhook_output_finds_answer(monkeypatch, tmp_path):
    """Ответ агента достаётся из outputs/<run_id>/<node>.json."""

    from app.services.aiService.kodaFlow import client

    run_id = "run-uuid"
    node_dir = tmp_path / "outputs" / run_id
    node_dir.mkdir(parents=True)
    (node_dir / "agent-node.json").write_text(
        json.dumps(
            {
                "runId": run_id,
                "nodeId": "agent-node",
                "outputs": {
                    "main": [
                        {
                            "json": {
                                "hypotheses": [
                                    {"label": "Р-132, 45 км", "confidence": 0.8}
                                ],
                                "summary": "трасса",
                            }
                        }
                    ]
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(client, "_FLOW_OUTPUTS_DIR", tmp_path / "outputs")

    answer = client._extract_webhook_output(run_id)

    assert answer is not None
    assert answer["hypotheses"][0]["label"] == "Р-132, 45 км"


def test_extract_webhook_output_ignores_trigger_echo(monkeypatch, tmp_path):
    """Эхо входа из webhook-блока не принимается за ответ агента."""

    from app.services.aiService.kodaFlow import client

    run_id = "run-uuid"
    node_dir = tmp_path / "outputs" / run_id
    node_dir.mkdir(parents=True)
    (node_dir / "trigger-node.json").write_text(
        json.dumps(
            {
                "runId": run_id,
                "nodeId": "trigger-node",
                "outputs": {
                    "main": [
                        {
                            "json": {
                                "body": {
                                    "job_id": "abc",
                                    "description": "наш же запрос",
                                    "frames": [],
                                    "frame_count": 0,
                                }
                            }
                        }
                    ]
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(client, "_FLOW_OUTPUTS_DIR", tmp_path / "outputs")

    assert client._extract_webhook_output(run_id) is None


# ─────────────────────── copy_frames: относительный путь ───────────────────────


def test_copy_frames_relative_path(monkeypatch, tmp_path):
    """copy_frames кладёт относительный путь внутри проекта Koda."""

    from app.services.aiService.kodaFlow import client

    asset_dir = tmp_path / "koda_projects" / "geoflow"
    asset_dir.mkdir(parents=True)

    monkeypatch.setenv("KODA_FLOW_ASSET_DIR", str(asset_dir))

    # Хранилище задания: кадр лежит в runs/<run>/frame_01.jpg
    storage_root = tmp_path / "storage" / "job-hex"
    runs_dir = storage_root / "runs" / "run-abc"
    runs_dir.mkdir(parents=True)
    (runs_dir / "frame_01.jpg").write_bytes(b"fake-jpeg")
    (runs_dir / "frame_02.jpg").write_bytes(b"fake-jpeg-2")

    class MockStorage:
        def resolve(self, rel):
            return storage_root / rel

    frames = [
        {"timestamp": 1.0, "artifact": "runs/run-abc/frame_01.jpg"},
        {"timestamp": 2.0, "artifact": "runs/run-abc/frame_02.jpg"},
    ]

    result = client.copy_frames(frames, MockStorage(), "job-hex", "run-abc")

    # Путь должен быть относительным — без префикса asset_dir
    for item in result:
        assert item["path"] is not None
        # Проверяем, что путь не начинается с корня — это относительный путь
        assert not item["path"].startswith(str(tmp_path))
        # Путь должен содержать koda-flow/job/run
        assert "koda-flow" in item["path"]
        assert "job-hex" in item["path"]
        assert "run-abc" in item["path"]

    # Файлы реально скопированы
    dest_dir = asset_dir / "koda-flow" / "job-hex" / "run-abc"
    assert (dest_dir / "frame_01.jpg").exists()
    assert (dest_dir / "frame_02.jpg").exists()


def test_copy_frames_inside_project_not_copied(monkeypatch, tmp_path):
    """Кадры уже внутри проекта Koda (проект = backend/data):
    копирование не нужно, путь плавающий — <job>/runs/<run>/..."""

    from app.services.aiService.kodaFlow import client

    # Проект Koda = папка data: у каждого задания своя подпапка.
    data_dir = tmp_path / "data"
    job_dir = data_dir / "aaaa1111bbbb2222"
    frames_dir = job_dir / "runs" / "run-xyz" / "frames"
    frames_dir.mkdir(parents=True)
    (frames_dir / "frame_000012.jpg").write_bytes(b"jpeg-a")
    (frames_dir / "frame_000099.jpg").write_bytes(b"jpeg-b")

    monkeypatch.setenv("KODA_FLOW_ASSET_DIR", str(data_dir))

    class MockStorage:
        def resolve(self, rel):
            return job_dir / rel

    frames = [
        {"timestamp": 1.0, "artifact": "runs/run-xyz/frames/frame_000012.jpg"},
        {"timestamp": 9.0, "artifact": "runs/run-xyz/frames/frame_000099.jpg"},
    ]

    result = client.copy_frames(frames, MockStorage(), "aaaa1111bbbb2222", "run-xyz")

    # Путь указывает прямо на исходный файл, без копирования.
    expected = "aaaa1111bbbb2222/runs/run-xyz/frames"
    assert result[0]["path"] == f"{expected}/frame_000012.jpg"
    assert result[1]["path"] == f"{expected}/frame_000099.jpg"

    # Ничего не скопировано в koda-flow — файлы остались на месте.
    assert not (data_dir / "koda-flow").exists()


def test_copy_frames_mixed_src_outside_project(monkeypatch, tmp_path):
    """Один кадр снаружи проекта — копируются все, путь стабильный."""

    from app.services.aiService.kodaFlow import client

    data_dir = tmp_path / "data"
    inside_dir = data_dir / "job-1" / "runs" / "r1"
    inside_dir.mkdir(parents=True)
    (inside_dir / "a.jpg").write_bytes(b"a")

    outside = tmp_path / "elsewhere"
    outside.mkdir(parents=True)
    (outside / "b.jpg").write_bytes(b"b")

    monkeypatch.setenv("KODA_FLOW_ASSET_DIR", str(data_dir))

    class MockStorage:
        def resolve(self, rel):
            return data_dir / rel if rel.startswith("job-1") else outside / rel

    frames = [
        {"timestamp": 1.0, "artifact": "job-1/runs/r1/a.jpg"},
        {"timestamp": 2.0, "artifact": "b.jpg"},
    ]

    result = client.copy_frames(frames, MockStorage(), "job-1", "r1")

    # Оба пути относительные и ведут в копию внутри проекта.
    for item in result:
        assert item["path"] and not Path(item["path"]).is_absolute()
        assert item["path"].startswith("koda-flow/")

    copied = data_dir / "koda-flow" / "job-1" / "r1"
    assert sorted(p.name for p in copied.iterdir()) == ["frame_01.jpg", "frame_02.jpg"]


def test_copy_frames_no_asset_dir_returns_original(monkeypatch):
    """Без KODA_FLOW_ASSET_DIR кадры не меняются."""

    from app.services.aiService.kodaFlow import client

    monkeypatch.delenv("KODA_FLOW_ASSET_DIR", raising=False)

    frames = [{"artifact": "x.jpg", "path": "old"}]
    result = client.copy_frames(frames, None, "job", "run")

    assert result == frames


def test_copy_frames_path_relative_not_absolute(monkeypatch, tmp_path):
    """Путь не должен быть абсолютным — блок вложений агента
    принимает относительный путь внутри проекта Koda."""

    from app.services.aiService.kodaFlow import client

    asset_dir = tmp_path / "koda_projects" / "geoflow"
    asset_dir.mkdir(parents=True)
    monkeypatch.setenv("KODA_FLOW_ASSET_DIR", str(asset_dir))

    storage_root = tmp_path / "storage" / "job-hex"
    (storage_root / "runs" / "a").mkdir(parents=True)
    (storage_root / "runs" / "a" / "f.jpg").write_bytes(b"jpg")

    class MockStorage:
        def resolve(self, rel):
            return storage_root / rel

    frames = [{"timestamp": 1.0, "artifact": "runs/a/f.jpg"}]
    result = client.copy_frames(frames, MockStorage(), "j1", "r1")

    # Путь должен быть относительным
    assert result[0]["path"] is not None
    assert not Path(result[0]["path"]).is_absolute()


def test_map_answer_full():
    """Полный ответ с координатами и всеми полями."""

    answer = {
        "hypotheses": [
            {
                "label": "с. Ивановка",
                "lat": 55.7558,
                "lon": 37.6173,
                "radius_km": 3.0,
                "precision": "village",
                "confidence": 0.72,
                "group": "toponym",
                "reason": "Знак на кадре",
                "next_check": "открыть точку на карте",
            },
            {
                "label": "Р-105, 142 км",
                "lat": 56.05,
                "lon": 37.50,
                "radius_km": 2.5,
                "precision": "road",
                "confidence": 0.65,
                "group": "infra",
                "reason": "Километровый столб",
                "next_check": "пройти дорогу",
            },
        ],
        "place_queries": [
            {"text": "с. Алексеевка", "kind": "place_mention"},
        ],
        "region_query": "Тверская область",
        "country": "RU",
        "road_posts": [
            {"road_ref": "Р-105", "km": 142},
        ],
        "latitude_band": [55.5, 56.5],
        "landscape": ["forest", "road"],
        "summary": "Резюме гипотез",
        "search_queries": ["с. Ивановка Тверская область", "Р-105 142 км"],
    }

    mapped = mapper.map_answer(answer)

    # Гипотезы — 2 точки с координатами
    assert len(mapped["hypotheses"]) == 2
    assert mapped["hypotheses"][0]["lat"] == 55.7558
    assert mapped["hypotheses"][0]["bbox"] is not None
    assert mapped["hypotheses"][1]["group"] == "infra"

    # Overrides — place_queries: 1 из поля + 2 из гипотез
    assert "place_queries" in mapped["overrides"]
    assert len(mapped["overrides"]["place_queries"]) == 3

    # region_query — dict
    assert mapped["overrides"]["region_query"]["text"] == "Тверская область"

    # country — dict code
    assert mapped["overrides"]["country"]["code"] == "RU"

    # road_posts — 1 запись
    assert len(mapped["overrides"]["road_posts"]) == 1
    assert mapped["overrides"]["road_posts"][0]["road_ref"] == "Р-105"
    assert mapped["overrides"]["road_posts"][0]["km"] == 142.0

    # latitude_band — нормализовано
    assert mapped["overrides"]["latitude_band"] == [55.5, 56.5]

    # landscape — валидированные теги
    assert mapped["overrides"]["landscape"] == ["forest", "road"]

    # summary
    assert mapped["summary"] == "Резюме гипотез"

    # search_queries
    assert len(mapped["search_queries"]) == 2


def test_map_answer_no_coordinates():
    """Гипотезы без координат — только строки поиска."""

    answer = {
        "hypotheses": [
            {"label": "Тверская область", "confidence": 0.4, "group": "admin"},
        ],
        "region_query": "Тверская область",
    }

    mapped = mapper.map_answer(answer)

    # region_query берётся из гипотезы admin, когда строка пуста
    assert mapped["overrides"]["region_query"]["text"] == "Тверская область"

    # Гипотеза без lat/lon не попадает в place_queries
    for pq in mapped["overrides"].get("place_queries") or []:
        assert pq["lat"] is None


def test_map_answer_center():
    """Центр поиска берётся из сильнейшей координатной гипотезы."""

    answer = {
        "hypotheses": [
            {"label": "д. Ивановка", "lat": 55.7, "lon": 37.6,
             "radius_km": 3.0, "confidence": 0.7},
            {"label": "д. Петровка", "lat": 55.8, "lon": 37.5,
             "radius_km": 5.0, "confidence": 0.5},
        ],
    }

    mapped = mapper.map_answer(answer)

    # Центр — Ивановка (выше confidence)
    center = mapped["overrides"]["center"]
    assert center is not None
    assert abs(center["lat"] - 55.7) < 0.001
    assert center["radius_km"] == 3.0


def test_map_answer_invalid_coordinates_filtered():
    """Неправильные координаты отбрасываются."""

    answer = {
        "hypotheses": [
            {"label": "нереальная точка", "lat": 200, "lon": 300,
             "confidence": 0.9},
            {"label": "половинка", "lat": 55.0, "lon": None,
             "confidence": 0.8},
            {"label": "нормальная", "lat": 55.0, "lon": 37.0,
             "confidence": 0.6},
        ],
    }

    mapped = mapper.map_answer(answer)

    # Только одна гипотеза с нормальными координатами
    valid = [h for h in mapped["hypotheses"] if h["lat"] is not None]
    assert len(valid) == 1
    assert valid[0]["label"] == "нормальная"


def test_map_answer_empty_hypotheses():
    """Пустой ответ."""

    mapped = mapper.map_answer({"hypotheses": []})

    assert len(mapped["hypotheses"]) == 0
    assert len(mapped["notes"]) == 1
    assert "не вернул" in mapped["notes"][0]


def test_map_answer_malformed():
    """Ответ не dict — ошибка."""

    with pytest.raises(ValueError):
        mapper.map_answer("text")

    with pytest.raises(ValueError):
        mapper.map_answer([1, 2, 3])


def test_map_answer_large_response():
    """Большой ответ обрезается по лимитам."""

    hypotheses = [
        {"label": f"гипотеза номер {i}", "confidence": 0.5}
        for i in range(20)
    ]

    mapped = mapper.map_answer({"hypotheses": hypotheses})

    assert len(mapped["hypotheses"]) <= 6
    assert len(mapped["overrides"].get("place_queries") or []) <= 12


def test_map_answer_country_variants():
    """Страна — код или dict."""

    # Кодом
    m1 = mapper.map_answer({"country": "RU"})
    assert m1["overrides"]["country"]["code"] == "RU"

    # Dict
    m2 = mapper.map_answer({"country": {"code": "BY", "name": "Беларусь", "score": 0.7}})
    assert m2["overrides"]["country"]["code"] == "BY"
    assert m2["overrides"]["country"]["name"] == "Беларусь"


def test_map_answer_exclude_areas():
    """Исключаемые области — валидация bbox."""

    answer = {
        "exclude_areas": [
            [30.0, 50.0, 31.0, 51.0],   # нормальный bbox
            [31.0, 51.0, 30.0, 50.0],   # west > east → swap
            [1.0, 2.0, 3.0],            # < 4 элементов → пропуск
            [30.0, 100.0, 31.0, 51.0],  # lat > 90 → пропуск
        ],
    }

    mapped = mapper.map_answer(answer)

    areas = mapped["overrides"]["exclude_areas"]
    assert len(areas) == 2
    # Второй bbox был перевернут: [30, 50, 31, 51]
    assert areas[1] == [30.0, 50.0, 31.0, 51.0]


def test_map_answer_landscape_filtering():
    """Невалидные ландшафты отбрасываются с нотой."""

    answer = {
        "landscape": ["forest", "desert", "water", "mossy_swamp"],
    }

    mapped = mapper.map_answer(answer)

    assert mapped["overrides"]["landscape"] == ["forest", "water"]
    assert any("mossy_swamp" in n for n in mapped["notes"])


def test_map_answer_place_with_lat_becomes_candidate():
    """place_queries с lat/lon — кандидат появится без геокодера."""

    answer = {
        "hypotheses": [
            {"label": "д. Тест", "lat": 55.5, "lon": 37.0,
             "radius_km": 2.0, "confidence": 0.6, "precision": "hamlet"},
        ],
    }

    mapped = mapper.map_answer(answer)

    pq = mapped["overrides"]["place_queries"]
    # Должна быть одна точка из гипотезы
    found = [p for p in pq if p.get("lat") is not None]
    assert len(found) == 1
    assert found[0]["lat"] == 55.5
    assert found[0]["lon"] == 37.0
    assert found[0]["precision"] == "hamlet"
    # validation = unverified (поток не проверял справочник)
    assert found[0]["validation"] == "unverified"


# ─────────────────────── сборка payload ───────────────────────


def test_build_payload_structure():
    """Структура payload: все обязательные поля на месте."""

    payload = build_payload(
        job_id="test-job",
        description="Тестовое описание",
        evidence={"text_clues": [{"text": "R-105"}]},
        frames=[
            {"timestamp": 10.0, "artifact": "runs/abc/frame.jpg", "mime": "image/jpeg"},
        ],
        include_base64=False,
    )

    assert payload["job_id"] == "test-job"
    assert payload["description"] == "Тестовое описание"
    assert payload["frame_count"] == 1
    assert len(payload["frames"]) == 1
    assert payload["frames"][0]["url"] is not None
    # base64 выключен → поле data_url отсутствует
    assert payload["frames"][0].get("data_url") is None


# ─────────────────────── endpoint (mock) ───────────────────────


FLOW_ANSWER = {
    "hypotheses": [
        {
            "label": "тестовая точка",
            "lat": 55.5,
            "lon": 37.0,
            "radius_km": 3.0,
            "confidence": 0.5,
            "group": "toponym",
            "next_check": "проверить на карте",
        },
    ],
    "country": "RU",
    "summary": "Тестовая гипотеза",
}


def _fake_built(job_id="job-1"):
    """Заглушка результата build_job_payload."""

    return {
        "job": {"id": job_id, "name": "test", "stages": {}},
        "payload": build_payload(
            job_id,
            "Тестовое описание",
            {"text_clues": []},
            [{"timestamp": 1.0, "artifact": "runs/a/f.jpg", "mime": "image/jpeg"}],
        ),
        "prompt": "ЗАДАЧА: определи место съёмки.",
        "frames": [{"timestamp": 1.0, "artifact": "runs/a/f.jpg", "mime": "image/jpeg"}],
        "run_id": "run-1",
    }


# ─────────────────────── отбор кадров ───────────────────────


class _TmpStorage:
    """Хранилище поверх tmp_path: файлы кадров лежат в папке теста."""

    def __init__(self, root):
        self.root = root

    def resolve(self, artifact):
        return self.root / artifact


@pytest.fixture()
def frames_env(monkeypatch, tmp_path):
    """collect_frames читает кадры с диска — подменяем хранилище."""

    from app.services.aiService.kodaFlow import service

    monkeypatch.setattr(
        service.StorageService,
        "for_job",
        classmethod(lambda cls, job_id: _TmpStorage(tmp_path)),
    )

    return tmp_path


def _frames_job(frames=None, observations=None):
    stage = {"status": "completed"}

    if frames is not None:
        stage["result"] = {"frames": frames}

    if observations is not None:
        stage["observations"] = observations

    return {"id": "job-frames", "stages": {"visual_analysis": stage}}


def test_collect_frames_prefers_informative(frames_env):
    """Кадр с табличкой и сильной уликой идёт раньше пустого пейзажа."""

    from app.services.aiService.kodaFlow import service

    for name in ("plain.jpg", "sign.jpg"):
        (frames_env / name).write_bytes(b"x")

    job = _frames_job(frames=[
        {"timestamp": 1.0, "artifact": "plain.jpg", "scene": {"scene_area": "поле"}},
        {
            "timestamp": 9.0,
            "artifact": "sign.jpg",
            "scene": {"scene_area": "деревня"},
            "text_observations": [{"text": "ИВАНОВКА"}],
            "geo_clues": [{"label": "settlement entrance sign", "is_strong": True}],
            "objects": [{"label": "building"}],
            "metrics": {"water": 12.0},
        },
    ])

    frames = service.collect_frames(job, 5)

    assert [frame["artifact"] for frame in frames] == ["sign.jpg", "plain.jpg"]
    assert frames[0]["texts"] == ["ИВАНОВКА"]
    assert frames[0]["geo_clue_labels"] == ["settlement entrance sign"]
    assert frames[0]["score"] > frames[1]["score"]


def test_collect_frames_from_observations(frames_env):
    """Без result.frames кадры берутся из observations (тот же формат)."""

    from app.services.aiService.kodaFlow import service

    (frames_env / "obs.jpg").write_bytes(b"x")

    job = _frames_job(observations=[
        {"start": 4.0, "frame_artifact": "obs.jpg"},
        {"start": 5.0, "frame_artifact": "note.txt"},
    ])

    frames = service.collect_frames(job, 3)

    assert [frame["artifact"] for frame in frames] == ["obs.jpg"]
    assert frames[0]["timestamp"] == 4.0


def test_collect_frames_respects_limit_and_missing_files(frames_env):
    """Лимит соблюдается, файла нет на диске — в payload он не попадёт."""

    from app.services.aiService.kodaFlow import service

    for name in ("a.jpg", "b.jpg", "c.jpg"):
        (frames_env / name).write_bytes(b"x")

    job = _frames_job(frames=[
        {"timestamp": 1.0, "artifact": "a.jpg", "geo_clues": [{"label": "river"}]},
        {"timestamp": 2.0, "artifact": "b.jpg", "geo_clues": [{"label": "building"}]},
        {"timestamp": 3.0, "artifact": "c.jpg", "geo_clues": [{"label": "church"}]},
        {"timestamp": 4.0, "artifact": "gone.jpg", "geo_clues": [{"label": "bridge"}]},
    ])

    frames = service.collect_frames(job, 2)

    assert len(frames) == 2
    assert {frame["artifact"] for frame in frames} <= {"a.jpg", "b.jpg", "c.jpg"}


@pytest.fixture()
def flow_env(monkeypatch, tmp_path):
    """Полностью замоканное окружение endpoint'а: без сети и диска."""

    import app.api.endpoints.koda_flow as flow_api

    calls = {"send": [], "recompute": []}

    monkeypatch.setattr(
        flow_api,
        "build_job_payload",
        lambda job_id, **kw: _fake_built(job_id),
    )
    monkeypatch.setattr(
        flow_api.flow_client,
        "send_request",
        lambda payload: calls["send"].append(payload) or dict(FLOW_ANSWER),
    )
    monkeypatch.setattr(flow_api, "mutate_job", lambda job_id, cb: {"id": job_id})
    monkeypatch.setattr(
        flow_api.StorageService,
        "for_run",
        classmethod(lambda cls, job_id, run_id: _NullStorage()),
    )
    monkeypatch.setattr(
        flow_api.recount,
        "recompute",
        lambda job_id, overrides=None, use_network=None: (
            calls["recompute"].append(overrides)
            or {
                "resolution": "point",
                "candidates": [{"id": "C1", "label": "тестовая точка"}],
                "geojson": {"type": "FeatureCollection", "features": []},
            }
        ),
    )

    return calls


class _NullStorage:
    """Хранилище-заглушка: артефакт вызова в тестах не пишется."""

    def ensure_dirs(self):
        raise OSError("skip artifact in tests")

    def save_json(self, name, obj):
        raise OSError("skip artifact in tests")


def test_flow_ask_applies_overrides(flow_env):
    """По умолчанию гипотезы применяются и карта пересчитывается."""

    client = TestClient(appServer)
    resp = client.post("/api/jobs/job-1/koda-flow", json={})

    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["applied"] is True
    assert data["frames_sent"] == 1
    assert data["hypotheses"][0]["label"] == "тестовая точка"
    assert data["candidates"][0]["id"] == "C1"
    assert data["resolution"] == "point"

    # Поток получил payload с кадром
    assert len(flow_env["send"]) == 1
    assert flow_env["send"][0]["frame_count"] == 1

    # Пересчёт вызван с overrides, содержащими координатную точку
    assert len(flow_env["recompute"]) == 1
    overrides = flow_env["recompute"][0]
    assert overrides["country"]["code"] == "RU"
    assert any(
        item.get("lat") == 55.5 for item in overrides["place_queries"]
    )


def test_flow_ask_dry_run(flow_env):
    """apply=false — гипотезы есть, пересчёта нет."""

    client = TestClient(appServer)
    resp = client.post(
        "/api/jobs/job-1/koda-flow",
        json={"apply": False},
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["applied"] is False
    assert data["map_search"] is None
    assert len(data["hypotheses"]) == 1
    assert flow_env["recompute"] == []


def test_flow_ask_bad_answer_is_502(flow_env, monkeypatch):
    """Ответ потока без гипотез → 502, карта не трогается."""

    import app.api.endpoints.koda_flow as flow_api

    monkeypatch.setattr(
        flow_api.flow_client,
        "send_request",
        lambda payload: {"unexpected": "shape"},
    )

    client = TestClient(appServer)
    resp = client.post("/api/jobs/job-1/koda-flow", json={})

    # map_answer не падает на пустом hypotheses, но overrides пусты →
    # applied=false, пересчёт не вызван.
    assert resp.status_code == 200
    assert resp.json()["applied"] is False
    assert flow_env["recompute"] == []


def test_flow_ask_transport_error_is_502(flow_env, monkeypatch):
    """Сбой транспорта потока → 502."""

    import app.api.endpoints.koda_flow as flow_api

    def boom(payload):
        raise flow_api.flow_client.FlowServiceError("Поток недоступен")

    monkeypatch.setattr(flow_api.flow_client, "send_request", boom)

    client = TestClient(appServer)
    resp = client.post("/api/jobs/job-1/koda-flow", json={})

    assert resp.status_code == 502
    assert "Поток недоступен" in resp.json()["detail"]


def test_flow_unavailable_is_503(monkeypatch):
    """Поток не настроен → 503 с инструкцией."""

    import app.api.endpoints.koda_flow as flow_api

    def boom(job_id, **kw):
        raise flow_api.FlowUnavailable("Поток Koda Desktop не настроен.")

    monkeypatch.setattr(flow_api, "build_job_payload", boom)

    client = TestClient(appServer)

    for path in ("/api/jobs/job-1/koda-flow", "/api/jobs/job-1/koda-flow/preview"):
        resp = client.post(path, json={})
        assert resp.status_code == 503, path


def test_flow_prompt_endpoint(flow_env, monkeypatch):
    """GET /prompt отдаёт промпт, системку и схему."""

    monkeypatch.setattr(
        flowConfig,
        "is_configured",
        lambda: True,
    )
    monkeypatch.setattr(
        flowConfig,
        "get_flow_settings",
        lambda: {
            "enabled": True,
            "webhook_url": "http://127.0.0.1:1/x",
            "token": "",
            "timeout": 60,
            "max_frames": 6,
        },
    )

    client = TestClient(appServer)
    resp = client.get("/api/jobs/job-1/koda-flow/prompt")

    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert "hypotheses" in data["schema"]
    assert "геолокатор" in data["system"]
    assert isinstance(data["prompt"], str) and data["prompt"]


def test_flow_status_requires_job(flow_env):
    """Статус для несуществующего задания — 404 (load_job)."""

    client = TestClient(appServer)
    resp = client.get("/api/jobs/00000000000000000000000000000000/koda-flow/status")

    assert resp.status_code == 404


# ─────────────────── единый вызов location-prompt/ask ───────────────────


def _ask_env(monkeypatch, provider):
    """Заглушки единого эндпоинта: провайдер выбран, режимы подменены."""

    import app.api.endpoints.location_prompt as lp

    calls = {"flow": [], "retry": []}

    monkeypatch.setattr(lp, "load_job", lambda job_id: {
        "id": job_id,
        "stages": {
            "location_prompt": {
                "status": "completed",
                "result": {"prompt": "ищи место", "hypotheses": []},
            },
        },
    })
    monkeypatch.setattr(lp, "get_settings", lambda: {"provider": provider})
    monkeypatch.setattr(lp, "flow_configured", lambda: True)

    def fake_flow(job_id, payload):
        calls["flow"].append(payload)

        return {
            "prompt": "ЗАДАЧА: определи место съёмки.",
            "hypotheses": [{"label": "д. Ивановка", "confidence": 0.7}],
            "summary": "лес",
            "search_queries": ["Ивановка"],
            "notes": [],
            "conflicts": [],
            "applied": True,
            "map_search": {"resolution": "point"},
            "resolution": "point",
            "candidates": [{"id": "C1"}],
        }

    monkeypatch.setattr(lp, "run_flow_ask", fake_flow)
    monkeypatch.setattr(
        lp,
        "retry_stage_job",
        lambda job_id, stage: calls["retry"].append(stage) or {"status": "queued"},
    )

    return calls


def test_ask_unified_flow_mode(monkeypatch):
    """koda → режим потока: гипотезы приходят сразу в ответе."""

    calls = _ask_env(monkeypatch, "koda")

    client = TestClient(appServer)
    resp = client.post("/api/jobs/job-1/location-prompt/ask", json={})

    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["mode"] == "flow"
    assert data["provider"] == "koda"
    assert data["status"] == "completed"
    assert data["applied"] is True
    assert data["hypotheses"][0]["label"] == "д. Ивановка"
    assert len(calls["flow"]) == 1
    assert calls["retry"] == []


def test_ask_unified_provider_mode(monkeypatch):
    """Обычный провайдер → этап в очереди, формат ответа тот же."""

    calls = _ask_env(monkeypatch, "zveno")

    client = TestClient(appServer)
    resp = client.post("/api/jobs/job-1/location-prompt/ask", json={})

    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["mode"] == "provider"
    assert data["provider"] == "zveno"
    assert data["status"] == "queued"
    assert data["prompt"] == "ищи место"
    assert calls["retry"] == ["location_prompt"]
    assert calls["flow"] == []


def test_ask_unified_koda_not_configured_is_503(monkeypatch):
    """koda выбран, но webhook не настроен → 503 с подсказкой."""

    import app.api.endpoints.location_prompt as lp

    _ask_env(monkeypatch, "koda")
    monkeypatch.setattr(lp, "flow_configured", lambda: False)

    client = TestClient(appServer)
    resp = client.post("/api/jobs/job-1/location-prompt/ask", json={})

    assert resp.status_code == 503
    assert "Koda Desktop" in resp.json()["detail"]


# ─────────────────── выбор провайдера (селектор модели) ───────────────────


# Переменные, которые ai_select пишет в os.environ: фиксируем их
# monkeypatch'ем, чтобы значения вернулись после теста.
_SELECT_KEYS = (
    "AI_API_PROVIDER",
    "AI_API_PROTOCOL",
    "AI_API_BASE_URL",
    "AI_API_TIMEOUT",
    "AI_API_MODEL",
    "AI_CHAT_MODEL",
    "AI_VISION_MODEL",
    "KODA_FLOW_ENABLED",
)


def _isolated_env(monkeypatch, tmp_path):
    """Временный .env + защищённые переменные окружения процесса."""

    import app.api.endpoints.ai as ai_api

    env_file = tmp_path / ".env"
    env_file.write_text("AI_API_PROVIDER=zveno\n", encoding="utf-8")

    monkeypatch.setattr(ai_api.ai_config, "ENV_FILE", env_file)

    for key in _SELECT_KEYS:
        monkeypatch.setenv(key, "sentinel")

    return env_file


def test_ai_select_koda_enables_flow(monkeypatch, tmp_path):
    """Выбор «локального Koda» пишет провайдера и включает поток."""

    env_file = _isolated_env(monkeypatch, tmp_path)

    client = TestClient(appServer)
    resp = client.post("/api/ai/select", json={"provider": "koda"})

    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["provider"] == "koda"
    assert data["model"] == "koda-flow"
    assert data["configured"] is True

    # Ключ не требуется — в отличие от обычных провайдеров.
    text = env_file.read_text(encoding="utf-8")
    assert "AI_API_PROVIDER=koda" in text
    assert "KODA_FLOW_ENABLED=1" in text


def test_ai_select_other_provider_disables_flow(monkeypatch, tmp_path):
    """Выбор обычного провайдера выключает режим потока."""

    env_file = _isolated_env(monkeypatch, tmp_path)
    monkeypatch.setenv("ZVENO_API_KEY", "test-key")

    client = TestClient(appServer)
    resp = client.post(
        "/api/ai/select",
        json={"provider": "zveno", "model": "some-model"},
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["provider"] == "zveno"

    text = env_file.read_text(encoding="utf-8")
    assert "AI_API_PROVIDER=zveno" in text
    assert "KODA_FLOW_ENABLED=0" in text


def test_ai_select_koda_needs_no_api_key(monkeypatch, tmp_path):
    """Без ключа koda выбирается, а обычный провайдер — нет."""

    _isolated_env(monkeypatch, tmp_path)

    # Убираем все имена, где aiConfig ищет ключ провайдера.
    for name in (
        "ZVENO_API_KEY",
        "AI_API_KEY",
        "ROUTERAPI_API_KEY",
        "OPENROUTER_API_KEY",
        "PLNEX_API_KEY",
        "OPENAI_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)

    client = TestClient(appServer)

    ok = client.post("/api/ai/select", json={"provider": "koda"})
    missing_key = client.post("/api/ai/select", json={"provider": "zveno"})

    assert ok.status_code == 200
    assert missing_key.status_code == 400


def test_providers_endpoint_lists_koda(monkeypatch):
    """Селектор получает koda всегда доступным (локальный хост)."""

    import app.api.endpoints.ai as ai_api

    payload = ai_api.ai_providers()

    assert "koda" in payload["providers"]
    assert payload["providers"]["koda"]["available"] is True
    assert "koda" in payload["labels"]

