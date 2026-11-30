"""Карта «привидений» Тверской губернии.

Сервис скачивает списки населённых мест (СНМ) Тверской губернии
1859 года, сопоставляет их с современными населёнными пунктами OSM
и сохраняет GeoJSON-артефакты.

Логика:
1. Загрузить каталог уездов pomnirod.ru.
2. Найти ссылку на страницу нужного уезда.
3. На странице уезда найти ссылку на СНМ 1859 года.
4. Скачать и распарсить список.
5. Сопоставить названия с современными OSM-местами.
6. Сохранить matched, ghosts и unresolved.
"""


from __future__ import annotations


import csv
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Callable

from app.config import DATA_DIR
from backend.app.services.ghostMapService.common.http import (
    HttpError,
    request_json,
    request_text,
)
from backend.app.services.ghostMapService.common.matching import best_match
from backend.app.services.ghostMapService.common.textnorm import normalize_name
from backend.app.services.ghostMapService.common.ttl_cache import TTLCache


ROOT = Path(
    os.getenv(
        "GHOST_MAP_DIR",
        str(DATA_DIR / "ghost_map"),
    )
)


PLACES_FILE = ROOT / "snm_1859_all.geojson"
GHOSTS_FILE = ROOT / "ghosts.geojson"
UNRESOLVED_FILE = ROOT / "unresolved.csv"
GEOCACHE_FILE = ROOT / "geocache.json"
META_FILE = ROOT / "meta.json"
MARKS_FILE = ROOT / "marks.json"
STATUS_FILE = ROOT / "status.json"
LOG_FILE = ROOT / "last_run.log"


CACHE_DIR = ROOT / "raw_html"
OSM_CACHE_FILE = ROOT / "osm_places_tver.json"


CATALOG_URL = (
    "https://pomnirod.ru/materialy-k-statyam/"
    "administrativno-territorialnoe-delenie-rossijskoj-imperii/"
    "gubernii-rossii/tverskaya-guberniya/"
    "naselennye-mesta-gubernii.html"
)


OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
)


UYEZD_LINK_RE = re.compile(
    r'<a[^>]+href="(?P<href>[^"]+)"[^>]*>'
    r"(?P<title>[^<]*(?:уезд|Уезд)[^<]*)"
    r"</a>",
    re.IGNORECASE,
)


SNM_1859_LINK_RE = re.compile(
    r'<a[^>]+href="(?P<href>[^"]+)"[^>]*>'
    r"(?P<title>[^<]*1859[^<]*)"
    r"</a>",
    re.IGNORECASE,
)


ROW_RE = re.compile(
    r"^(?:\d{1,5}[.)]?\s+)?"
    r"(?P<name>[А-ЯЁ][^0-9(]+?)(?:\s*\((?P<alias>[^)]+)\))?\s+"
    r"(?P<kind>с\.|д\.|сц\.|пог\.|хут\.|высел\.|сл\.|скот\.\s*дв\.)\s*"
    r"(?:(?P<type>[А-Яа-я][А-Яа-я. ]{0,20}?)\s+)?"
    r"при\s+(?P<position>[^0-9]+?)\s*"
    r"(?P<nums>[\d\s.]+)$",
    re.MULTILINE | re.IGNORECASE,
)


class GhostMapError(RuntimeError):
    """Понятная ошибка генерации."""


class GenerationBusy(GhostMapError):
    """Попытка запустить вторую генерацию одновременно."""


_LOCK = RLock()

_EXECUTOR = ThreadPoolExecutor(
    max_workers=1,
    thread_name_prefix="ghost-map",
)

_GEOCACHE: dict | None = None

_ROADS_CACHE = TTLCache(ttl=600.0, limit=128)



# ────────────────────────────────────────────────────────────
# Файлы и статус
# ────────────────────────────────────────────────────────────


def ensure_dirs() -> None:
    ROOT.mkdir(
        parents=True,
        exist_ok=True,
    )

    CACHE_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )



def _now() -> str:
    return datetime.now(
        timezone.utc,
    ).isoformat()



def _read_json(
    path: Path,
    default=None,
):
    try:
        return json.loads(
            path.read_text(
                encoding="utf-8",
            )
        )

    except (
        OSError,
        ValueError,
    ):
        return default



def _write_json(
    path: Path,
    payload,
) -> None:
    ensure_dirs()

    path.write_text(
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )



def _initial_status() -> dict:
    saved = _read_json(
        STATUS_FILE,
        {},
    ) or {}


    if saved.get("running"):
        saved.update(
            running=False,
            state="interrupted",
            message=(
                "Предыдущая генерация "
                "прервана перезапуском."
            ),
            finished_at=(
                saved.get("finished_at")
                or _now()
            ),
        )


    return {
        "running": False,
        "state": "idle",
        "progress": 0,
        "message": (
            "Генерация ещё не запускалась."
        ),
        "started_at": None,
        "finished_at": None,
        "error": None,
        **saved,
    }



_STATUS = _initial_status()



def _set_status(**patch) -> None:
    with _LOCK:
        _STATUS.update(patch)

        try:
            _write_json(
                STATUS_FILE,
                _STATUS,
            )

        except OSError:
            pass



def status() -> dict:
    with _LOCK:
        payload = dict(_STATUS)

    payload["meta"] = _read_json(
        META_FILE,
        None,
    )

    return payload



def _log(message: str) -> None:
    ensure_dirs()

    line = (
        f"{_now()} {message}"
    )

    try:
        with LOG_FILE.open(
            "a",
            encoding="utf-8",
        ) as handle:
            handle.write(
                line + "\n",
            )

    except OSError:
        pass



# ────────────────────────────────────────────────────────────
# Сеть
# ────────────────────────────────────────────────────────────


def fetch_html(
    url: str,
    cache_name: str,
) -> str | None:
    ensure_dirs()

    cache = CACHE_DIR / cache_name


    if cache.is_file():
        return cache.read_text(
            encoding="utf-8",
        )


    try:
        text = request_text(
            url,
            timeout=30,
            attempts=2,
        )

    except HttpError as error:
        _log(
            f"pomnirod: сеть недоступна "
            f"({error})"
        )

        return None

    if len(text) <= 3000:
        _log(
            f"pomnirod: слишком короткий ответ "
            f"({len(text)} символов) для {url}"
        )

        return None

    cache.write_text(
        text,
        encoding="utf-8",
    )

    time.sleep(1.5)

    return text



def _absolute_url(href: str) -> str:
    if href.startswith("http"):
        return href

    if href.startswith("/"):
        return (
            "https://pomnirod.ru"
            + href
        )

    return href



def fetch_uyezd_links() -> dict[str, str]:
    """Получить реальные ссылки на страницы уездов."""


    html = fetch_html(
        CATALOG_URL,
        "catalog.html",
    )


    if not html:
        raise GhostMapError(
            "Не удалось загрузить каталог "
            "уездов pomnirod.ru."
        )


    links = {}


    for match in UYEZD_LINK_RE.finditer(html):
        title = re.sub(
            r"\s+",
            " ",
            match.group("title"),
        ).strip()

        href = _absolute_url(
            match.group("href"),
        )

        key = title.lower().replace(
            " уезд тверской губернии.",
            "",
        ).replace(
            " уезд тверской губернии",
            "",
        ).strip()


        if key:
            links[key] = href


    if not links:
        raise GhostMapError(
            "В каталоге не найдено "
            "ссылок на уезды."
        )


    return links



def find_1859_link(html: str) -> str | None:
    """Найти ссылку на СНМ 1859 года на странице уезда."""


    match = SNM_1859_LINK_RE.search(html)


    if not match:
        return None


    return _absolute_url(
        match.group("href"),
    )



def _overpass(
    query: str,
    timeout: int,
) -> dict:
    try:
        return request_json(
            OVERPASS_URLS,
            method="POST",
            data={"data": query},
            timeout=timeout,
            attempts=2,
        )

    except HttpError as error:
        _log(f"overpass: {error}")

        raise GhostMapError(
            "Overpass недоступен: "
            f"{error}. "
            "Проверьте сеть или положите кэш "
            "osm_places_tver.json."
        ) from error



def fetch_modern_places() -> list[dict]:
    ensure_dirs()


    if OSM_CACHE_FILE.is_file():
        cached = _read_json(
            OSM_CACHE_FILE,
            {},
        ) or {}

        elements = cached.get("elements")


        if elements:
            return elements


    query = """
[out:json][180];
area["ISO3166-2"="RU-TVE"]->.a;
nwr(area.a)[place~"^(village|hamlet|town)$"];
out center tags;
"""


    data = _overpass(
        query,
        timeout=180,
    )

    _write_json(
        OSM_CACHE_FILE,
        data,
    )

    return data.get("elements") or []



def _geocache() -> dict:
    global _GEOCACHE


    if _GEOCACHE is None:
        _GEOCACHE = _read_json(
            GEOCACHE_FILE,
            {},
        ) or {}


    return _GEOCACHE



def geocode(name: str) -> list[dict]:
    cache = _geocache()
    key = normalize_name(name)


    if key in cache:
        return cache[key]


    params = {
        "q": (
            f"{name}, Тверская область, Россия"
        ),
        "format": "jsonv2",
        "limit": 3,
        "countrycodes": "ru",
        "viewbox": (
            "31.0,58.9,38.6,56.2"
        ),
        "bounded": 1,
    }


    try:
        payload = request_json(
            "https://nominatim.openstreetmap.org/search",
            params=params,
            timeout=20,
            attempts=2,
        )
        result = [
            {
                "lat": float(item["lat"]),
                "lon": float(item["lon"]),
                "display": item.get(
                    "display_name",
                    "",
                ),
            }
            for item in payload
        ]

    except (HttpError, KeyError, TypeError, ValueError) as error:
        _log(
            f"nominatim {name}: {error}"
        )

        result = []


    cache[key] = result
    _write_json(
        GEOCACHE_FILE,
        cache,
    )

    time.sleep(1.1)

    return result



# ────────────────────────────────────────────────────────────
# Парсинг СНМ
# ────────────────────────────────────────────────────────────


def parse_snm(html: str) -> list[dict]:
    """Разобрать текст СНМ в список населённых мест."""


    text = html.replace(
        "&nbsp;",
        " ",
    ).replace(
        "\xa0",
        " ",
    )


    rows = []


    for match in ROW_RE.finditer(text):
        name = match.group("name").strip().strip(
            ",;",
        )


        if not name or len(name) < 3:
            continue


        numbers = [
            float(value)
            for value in re.findall(
                r"\d+(?:\.\d+)?",
                match.group("nums"),
            )
        ]


        rows.append({
            "name": name,
            "alias": (
                match.group("alias") or ""
            ).strip() or None,
            "kind": match.group("kind").strip(),
            "position": match.group(
                "position",
            ).strip(" .,"),
            "numbers": numbers,
        })


    return rows



def to_geojson(
    items: list[dict],
) -> dict:
    features = []


    for item in items:
        if (
            item.get("lat") is None
            or item.get("lon") is None
        ):
            continue


        features.append({
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [
                    item["lon"],
                    item["lat"],
                ],
            },
            "properties": {
                key: value
                for key, value in item.items()
                if key not in (
                    "lat",
                    "lon",
                )
            },
        })


    return {
        "type": "FeatureCollection",
        "features": features,
    }



def _empty_collection() -> dict:
    return {
        "type": "FeatureCollection",
        "features": [],
    }



# ────────────────────────────────────────────────────────────
# Генерация
# ────────────────────────────────────────────────────────────


def run_generation(
    options: dict | None = None,
) -> dict:
    options = dict(options or {})

    use_nominatim = bool(
        options.get("use_nominatim")
    )

    skip_fetch = bool(
        options.get("skip_fetch")
    )

    requested = str(
        options.get("uyezd") or ""
    ).strip().lower()


    ensure_dirs()

    _log(
        "СТАРТ генерации: "
        f"уезд={requested or 'все'}, "
        f"nominatim={use_nominatim}"
    )

    _set_status(
        progress=1,
        message="Загрузка каталога уездов…",
    )


    links = fetch_uyezd_links()


    if requested:
        names = [
            name
            for name in links
            if requested in name
        ]


        if not names:
            raise GhostMapError(
                f"Неизвестный уезд: {requested}. "
                f"Доступны: {', '.join(links)}."
            )


    else:
        names = list(links)


    all_rows: list[dict] = []


    for index, name in enumerate(names):
        _set_status(
            progress=(
                2
                + 20
                * index
                / max(len(names), 1)
            ),
            message=f"СНМ: {name}",
        )


        if skip_fetch:
            html = _read_cached(
                f"{name}.html",
            )


            if not html:
                _log(
                    f"{name}: нет кэша "
                    f"raw_html/{name}.html"
                )

                continue


        else:
            uyezd_html = fetch_html(
                links[name],
                f"{name}.html",
            )


            if not uyezd_html:
                _log(
                    f"{name}: страница уезда "
                    "не получена"
                )

                continue


            snm_url = find_1859_link(
                uyezd_html,
            )


            if not snm_url:
                _log(
                    f"{name}: ссылка на СНМ "
                    "1859 не найдена"
                )

                continue


            html = fetch_html(
                snm_url,
                f"{name}_1859.html",
            )


            if not html:
                _log(
                    f"{name}: страница СНМ "
                    "1859 не получена"
                )

                continue


        rows = parse_snm(html)


        for row in rows:
            row["uyezd"] = name


        all_rows.extend(rows)

        _log(
            f"{name}: распарсено "
            f"{len(rows)} НП"
        )


    if not all_rows:
        raise GhostMapError(
            "Не распарсено ни одной строки. "
            "Проверьте HTML в "
            "data/ghost_map/raw_html/."
        )


    _set_status(
        progress=25,
        message=(
            f"Загружено НП: {len(all_rows)}. "
            "Загрузка OSM…"
        ),
    )


    modern = []


    for element in fetch_modern_places():
        tags = element.get("tags", {})
        name = tags.get("name")


        if not name:
            continue


        lat = element.get("lat") or (
            element.get("center", {}).get("lat")
        )

        lon = element.get("lon") or (
            element.get("center", {}).get("lon")
        )


        if lat is None or lon is None:
            continue


        modern.append({
            "name": name,
            "lat": float(lat),
            "lon": float(lon),
            "place": tags.get("place", ""),
        })


    _set_status(
        progress=40,
        message=(
            f"Современных НП OSM: "
            f"{len(modern)}. Сопоставление…"
        ),
    )


    by_name: dict[str, list[dict]] = {}


    for item in modern:
        by_name.setdefault(
            normalize_name(item["name"]),
            [],
        ).append(item)


    matched: list[dict] = []
    ghosts: list[dict] = []
    unresolved: list[dict] = []

    total = len(all_rows)
    geocoded = 0


    for index, row in enumerate(all_rows):
        normalized = normalize_name(
            row["name"],
        )

        candidates = by_name.get(
            normalized,
            [],
        )

        hit = (
            candidates[0]
            if candidates
            else None
        )


        if len(candidates) > 1:
            row["ambiguous"] = True


        if hit is None:
            best = best_match(normalized, by_name)


            if best:
                hit = by_name[best][0]
                row["fuzzy"] = True


        if hit is not None:
            row.update(
                lat=hit["lat"],
                lon=hit["lon"],
                match="osm",
                modern_name=hit["name"],
            )

            matched.append(row)
            continue


        ghost = dict(row)


        if use_nominatim:
            result = geocode(
                row["name"],
            )

            geocoded += 1


            if result:
                ghost.update(
                    lat=result[0]["lat"],
                    lon=result[0]["lon"],
                    match="nominatim",
                    modern_name=result[0][
                        "display"
                    ],
                    approximate=True,
                )


        ghosts.append(ghost)


        if ghost.get("lat") is None:
            unresolved.append(ghost)


        if use_nominatim and index % 10 == 0:
            _set_status(
                progress=(
                    45
                    + 45
                    * index
                    / max(total, 1)
                ),
                message=(
                    f"Nominatim: {geocoded} "
                    f"из ~{total}"
                ),
            )


    _set_status(
        progress=92,
        message="Сохранение артефактов…",
    )


    places_geojson = to_geojson(matched)
    ghosts_geojson = to_geojson(ghosts)


    _write_json(
        PLACES_FILE,
        places_geojson,
    )

    _write_json(
        GHOSTS_FILE,
        ghosts_geojson,
    )


    with UNRESOLVED_FILE.open(
        "w",
        encoding="utf-8-sig",
        newline="",
    ) as handle:
        writer = csv.writer(
            handle,
            delimiter=";",
        )

        writer.writerow([
            "уезд",
            "название",
            "альтернативное",
            "тип",
            "при",
            "жителей",
        ])


        for row in unresolved:
            population = (
                row["numbers"][-2:]
                if len(row["numbers"]) >= 2
                else []
            )

            writer.writerow([
                row["uyezd"],
                row["name"],
                row.get("alias") or "",
                row["kind"],
                row["position"],
                " + ".join(
                    map(
                        str,
                        population,
                    )
                ),
            ])


    meta = {
        "generated_at": _now(),
        "uyezds": names,
        "options": {
            "uyezd": requested or None,
            "use_nominatim": use_nominatim,
            "skip_fetch": skip_fetch,
        },
        "counts": {
            "parsed": len(all_rows),
            "matched": len(matched),
            "ghosts": len(ghosts),
            "unresolved": len(unresolved),
            "matched_osm": len(matched),
            "matched_nominatim": sum(
                1
                for item in ghosts
                if item.get("match")
                == "nominatim"
            ),
        },
        "files": {
            "places": PLACES_FILE.name,
            "ghosts": GHOSTS_FILE.name,
            "unresolved": UNRESOLVED_FILE.name,
            "geocache": GEOCACHE_FILE.name,
        },
    }


    _write_json(
        META_FILE,
        meta,
    )

    _log(
        "ГОТОВО: "
        f"НП={len(all_rows)}, "
        f"совпало={len(matched)}, "
        f"привидений={len(ghosts)}, "
        f"без координат={len(unresolved)}"
    )


    _set_status(
        running=False,
        state="completed",
        progress=100,
        message=(
            "Готово: "
            f"совпало {len(matched)}, "
            f"привидений {len(ghosts)}, "
            f"без координат {len(unresolved)}."
        ),
        finished_at=_now(),
        error=None,
        meta=meta,
    )


    return meta



def _read_cached(name: str) -> str | None:
    path = CACHE_DIR / name


    if not path.is_file():
        return None


    return path.read_text(
        encoding="utf-8",
    )



def _run_generation(options: dict) -> None:
    try:
        meta = run_generation(options)

        _set_status(
            running=False,
            state="completed",
            progress=100,
            message=(
                "Готово: "
                f"совпало {meta['counts']['matched']}, "
                f"привидений {meta['counts']['ghosts']}, "
                f"без координат "
                f"{meta['counts']['unresolved']}."
            ),
            finished_at=_now(),
            error=None,
            meta=meta,
        )


    except Exception as error:
        _log(
            f"ОШИБКА: {error}"
        )

        _set_status(
            running=False,
            state="failed",
            message=str(error)[:1000],
            finished_at=_now(),
            error=str(error)[:2000],
        )



def start_generation(
    options: dict | None = None,
) -> dict:
    with _LOCK:
        if _STATUS.get("running"):
            raise GenerationBusy(
                "Генерация уже выполняется. "
                "Дождитесь завершения."
            )


        _STATUS.update(
            running=True,
            state="running",
            progress=0,
            message="Задача принята.",
            started_at=_now(),
            finished_at=None,
            error=None,
        )


        _write_json(
            STATUS_FILE,
            _STATUS,
        )

        _EXECUTOR.submit(
            _run_generation,
            dict(options or {}),
        )


    return {
        "task": "accepted",
    }



# ────────────────────────────────────────────────────────────
# Чтение артефактов
# ────────────────────────────────────────────────────────────


def read_outputs() -> dict:
    if not PLACES_FILE.is_file():
        raise FileNotFoundError(
            "Карта ещё не генерировалась: "
            "нет snm_1859_all.geojson."
        )


    places = _read_json(
        PLACES_FILE,
        _empty_collection(),
    )

    ghosts = _read_json(
        GHOSTS_FILE,
        _empty_collection(),
    )

    meta = _read_json(
        META_FILE,
        {},
    ) or {}


    return {
        "places": places,
        "ghosts": ghosts,
        "meta": meta,
    }



def read_places() -> dict:
    if not PLACES_FILE.is_file():
        raise FileNotFoundError(
            "Карта ещё не генерировалась: "
            "нет snm_1859_all.geojson."
        )


    return _read_json(
        PLACES_FILE,
        _empty_collection(),
    )



def read_ghosts() -> dict:
    if not GHOSTS_FILE.is_file():
        raise FileNotFoundError(
            "Карта ещё не генерировалась: "
            "нет ghosts.geojson."
        )


    return _read_json(
        GHOSTS_FILE,
        _empty_collection(),
    )



def read_meta() -> dict:
    return _read_json(
        META_FILE,
        {},
    ) or {}



# ────────────────────────────────────────────────────────────
# Ручные отметки
# ────────────────────────────────────────────────────────────


def read_marks() -> list[dict]:
    marks = _read_json(
        MARKS_FILE,
        [],
    ) or []

    return (
        marks
        if isinstance(marks, list)
        else []
    )



def add_marks(
    payload: dict | list[dict],
) -> list[dict]:
    ensure_dirs()

    items = (
        payload
        if isinstance(payload, list)
        else [payload]
    )

    marks = read_marks()


    for item in items:
        if not isinstance(item, dict):
            raise ValueError(
                "Отметка должна быть объектом."
            )


        name = str(
            item.get("name") or ""
        ).strip()


        if not name:
            raise ValueError(
                "У отметки должно быть имя."
            )


        try:
            lat = float(item.get("lat"))
            lon = float(item.get("lon"))


        except (
            TypeError,
            ValueError,
        ):
            raise ValueError(
                "Нужны числовые lat и lon."
            ) from None


        if (
            not -90 <= lat <= 90
            or not -180 <= lon <= 180
        ):
            raise ValueError(
                "Координаты вне допустимого "
                "диапазона."
            )


        marks.append({
            "id": (
                f"mark-{int(time.time() * 1000)}"
                f"-{len(marks)}"
            ),
            "name": name,
            "lat": lat,
            "lon": lon,
            "note": str(
                item.get("note") or ""
            ).strip() or None,
            "created_at": _now(),
        })


    _write_json(
        MARKS_FILE,
        marks,
    )

    return marks



def delete_mark(mark_id: str) -> list[dict]:
    marks = [
        mark
        for mark in read_marks()
        if mark.get("id") != mark_id
    ]


    _write_json(
        MARKS_FILE,
        marks,
    )

    return marks



# ────────────────────────────────────────────────────────────
# Дороги
# ────────────────────────────────────────────────────────────


def _parse_bbox(value: str) -> tuple:
    parts = [
        part.strip()
        for part in str(value).split(",")
    ]


    if len(parts) != 4:
        raise ValueError(
            "bbox должен быть в формате "
            "west,south,east,north."
        )


    try:
        west, south, east, north = (
            float(part)
            for part in parts
        )


    except ValueError:
        raise ValueError(
            "bbox должен содержать четыре числа."
        ) from None


    if not (-180 <= west < east <= 180):
        raise ValueError(
            "Некорректные долготы в bbox."
        )


    if not (-90 <= south < north <= 90):
        raise ValueError(
            "Некорректные широты в bbox."
        )


    return (
        west,
        south,
        east,
        north,
    )



def _overpass_to_geojson(data: dict) -> dict:
    features = []


    for element in data.get("elements") or []:
        tags = element.get("tags") or {}


        if (
            element.get("type") == "way"
            and element.get("geometry")
        ):
            coordinates = [
                [
                    point["lon"],
                    point["lat"],
                ]
                for point in element["geometry"]
                if point.get("lon") is not None
                and point.get("lat") is not None
            ]


            if len(coordinates) < 2:
                continue


            features.append({
                "type": "Feature",
                "geometry": {
                    "type": "LineString",
                    "coordinates": coordinates,
                },
                "properties": {
                    "osm_id": element.get("id"),
                    "highway": tags.get("highway"),
                    "name": tags.get("name"),
                    "ref": tags.get("ref"),
                },
            })


        elif (
            element.get("type") == "node"
            and tags.get("place")
        ):
            lat = element.get("lat")
            lon = element.get("lon")


            if lat is None or lon is None:
                continue


            features.append({
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": [lon, lat],
                },
                "properties": {
                    "osm_id": element.get("id"),
                    "place": tags.get("place"),
                    "name": tags.get("name"),
                },
            })


    return {
        "type": "FeatureCollection",
        "features": features,
    }



def roads(bbox: str) -> dict:
    west, south, east, north = _parse_bbox(
        bbox,
    )

    key = (
        round(west, 3),
        round(south, 3),
        round(east, 3),
        round(north, 3),
    )


    cached = _ROADS_CACHE.get(key)


    if cached is not None:
        return cached


    query = f"""
[out:json][60];
(
  way["highway"~"^(secondary|tertiary|unclassified)$"]
    ({south},{west},{north},{east});
  node["place"~"^(village|hamlet|town)$"]
    ({south},{west},{north},{east});
);
out geom;
"""


    payload = _overpass(
        query,
        timeout=60,
    )

    result = _overpass_to_geojson(payload)

    result["meta"] = {
        "bbox": [
            west,
            south,
            east,
            north,
        ],
        "count": len(result["features"]),
    }


    _ROADS_CACHE.set(key, result)

    return result



__all__ = [
    "GenerationBusy",
    "GhostMapError",
    "ROOT",
    "add_marks",
    "delete_mark",
    "fetch_uyezd_links",
    "find_1859_link",
    "parse_snm",
    "read_ghosts",
    "read_marks",
    "read_meta",
    "read_outputs",
    "read_places",
    "roads",
    "run_generation",
    "start_generation",
    "status",
]