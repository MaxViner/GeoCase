"""Карта «привидений» Тверской губернии.

Единственный первичный источник — HTML-страницы pomnirod.ru со
структурированными списками населённых мест по уездам за 1859 год.

Артефакты лежат в ``data/ghost_map/``. Долгая генерация выполняется
в фоновом потоке.
"""

from __future__ import annotations

import csv
import os
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from urllib.parse import urlparse

from app.config import DATA_DIR
from app.services.ghostMapService.common.http import (
    HttpError,
    request_json,
    request_text,
)
from app.services.ghostMapService.common.matching import best_match
from app.services.ghostMapService.common.status import (
    append_log,
    read_json as _read_json,
    write_json as _write_json,
)
from app.services.ghostMapService.common.textnorm import normalize_name
from app.services.ghostMapService.common.ttl_cache import TTLCache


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
OSM_CACHE_FILE = ROOT / "osm_places_tver.json"

CACHE_DIR = ROOT / "raw_html"

USER_AGENT = {
    "User-Agent": "video-service-ghost-map/1.0 (local research)",
}

OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)

VALID_SOURCES = ("pomnirod",)

# ─────────────────────── pomnirod.ru ───────────────────────

POMNIROD_TPL = (
    "https://pomnirod.ru/materialy-k-statyam/"
    "administrativno-territorialnoe-delenie-rossijskoj-imperii/"
    "gubernii-rossii/tverskaya-guberniya/naselennye-mesta-gubernii/"
    "{slug}/naselennye-mesta-{slug}/"
    "spisok-naselennyh-mest-{uzda}-uezda-za-1859-g.html"
)

UYEZDS = {
    "тверской": "tverskoj-uezd-tverskoj-gubernii",
    "бежецкий": "bezhetskij-uezd-tverskoj-gubernii",
    "весьегонский": "vesegonskij-uezd-tverskoj-gubernii",
    "вышневолоцкий": "vyshnevolockij-uezd-tverskoj-gubernii",
    "зубцовский": "zubcovskij-uezd-tverskoj-gubernii",
    "калязинский": "kalyazinskij-uezd-tverskoj-gubernii",
    "кашинский": "kashinskij-uezd-tverskoj-gubernii",
    "корчевский": "korchewskij-uezd-tverskoj-gubernii",
    "новоторжский": "novotorzhskij-uezd-tverskoj-gubernii",
    "осташковский": "ostashkovskij-uezd-tverskoj-gubernii",
    "ржевский": "rzhevskij-uezd-tverskoj-gubernii",
    "старицкий": "starickij-uezd-tverskoj-gubernii",
}

UYEZD_GEN = {
    "тверской": "tverskogo",
    "бежецкий": "bezhetskogo",
    "весьегонский": "vesegonskogo",
    "вышневолоцкий": "vyshnevolockogo",
    "зубцовский": "zubcovskogo",
    "калязинский": "kalyazinskogo",
    "кашинский": "kashinskogo",
    "корчевский": "korchewskogo",
    "новоторжский": "novotorzhskogo",
    "осташковский": "ostashkovskogo",
    "ржевский": "rzhevskogo",
    "старицкий": "starickogo",
}


def uyezd_url(name: str) -> str:
    try:
        return POMNIROD_TPL.format(
            slug=UYEZDS[name],
            uzda=UYEZD_GEN[name],
        )
    except KeyError:
        raise GhostMapError(
            f"Неизвестный уезд: {name}"
        ) from None


ROW_SEP = re.compile(r"\s*\|\s*")

ROW_RE = re.compile(
    r"(?P<num>\d{3,5})\s+"
    r"(?P<name>[А-ЯЁ][А-ЯЁа-яё\s\-]{1,60}?"
    r"(?:\s*\((?P<alias>[^)]+)\))?)\s+"
    r"(?P<kind>станция|сц|скот\.?\s*дв|пог|хут|высел|сл|с|д)\.\s*"
    r"(?P<ptype>"
    r"в\.\s*Пут\.\s*Сообщ\.|"
    r"(?:вл|каз|удил|влад|общ|соб|церк|зап|м)\.?"
    r"(?:\s*[иИ]\s*(?:вл|каз)\.?)?"
    r")\s+"
    r"при\.?\s*"
    r"(?P<position>[^0-9]+?)"
    r"(?P<nums>\d[\d\s.]{0,40}?)"
    r"(?=\s*\d{3,5}\s+[А-ЯЁ]|\s*$|\s+По\s)",
    re.IGNORECASE,
)


# ─────────────────────── общие ───────────────────────


class GhostMapError(RuntimeError):
    """Понятная ошибка генерации для API и лога."""


class GenerationBusy(GhostMapError):
    """Попытка запустить вторую генерацию одновременно."""


_LOCK = RLock()
_GEOCACHE_LOCK = RLock()
_EXECUTOR = ThreadPoolExecutor(
    max_workers=1,
    thread_name_prefix="ghost-map",
)

_GEOCACHE: dict | None = None
_GEOCACHE_DIRTY = 0
_GEOCACHE_FLUSH_LIMIT = 25

_ROADS_CACHE = TTLCache(ttl=600.0, limit=128)


# ─────────────────────── статус и логи ───────────────────────


def ensure_dirs() -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _initial_status() -> dict:
    saved = _read_json(STATUS_FILE, {}) or {}

    if saved.get("running"):
        saved["running"] = False
        saved["state"] = "interrupted"
        saved["message"] = (
            "Предыдущая генерация прервана перезапуском."
        )
        saved["finished_at"] = (
            saved.get("finished_at") or _now()
        )

    return {
        "running": False,
        "state": "idle",
        "progress": 0,
        "message": "Генерация ещё не запускалась.",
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
            _write_json(STATUS_FILE, _STATUS)
        except OSError:
            pass


def status() -> dict:
    with _LOCK:
        payload = dict(_STATUS)

    payload["meta"] = _read_json(META_FILE, None)
    payload["uyezds"] = list(UYEZDS)
    return payload


def _log(message: str) -> None:
    append_log(LOG_FILE, message)


# ─────────────────────── сеть ───────────────────────


def fetch_html(url: str, cache_name: str) -> str:
    """Получить HTML pomnirod с кэшем.

    Возвращает текст страницы или бросает GhostMapError:
    pomnirod — единственный первичный источник.
    """
    ensure_dirs()
    cache = CACHE_DIR / cache_name

    if cache.is_file():
        return cache.read_text(encoding="utf-8")

    try:
        text = request_text(
            url,
            timeout=30,
            attempts=2,
        )

    except HttpError as error:
        raise GhostMapError(
            f"pomnirod недоступен: {error}; URL: {url}"
        ) from error

    if len(text) <= 3000:
        raise GhostMapError(
            f"pomnirod вернул слишком короткий ответ "
            f"({len(text)} символов) для {url}"
        )

    cache.write_text(text, encoding="utf-8")
    time.sleep(1.5)

    return text


# ─────────────────────── парсинг ───────────────────────


def _parse_pipe_rows(text: str) -> list[dict]:
    """Разобрать табличные строки, разделённые ``|``."""
    rows: list[dict] = []

    for line in text.splitlines():
        line = line.strip()

        if line.count("|") < 3:
            continue

        parts = ROW_SEP.split(line)

        if len(parts) < 5:
            continue

        number_raw = parts[0].strip()

        if number_raw.isdigit() or (
            number_raw and number_raw[0].isdigit()
        ):
            name = parts[1].strip()
            kind = parts[2].strip()
            position = parts[3].strip()
            rest = parts[4:]
        else:
            name = parts[0].strip()
            kind = parts[1].strip()
            position = parts[2].strip()
            rest = parts[3:]

        if not name or len(name) < 2:
            continue

        numbers: list[float] = []

        for token in rest:
            for match in re.findall(
                r"\d+(?:\.\d+)?",
                token,
            ):
                try:
                    numbers.append(float(match))
                except ValueError:
                    pass

        rows.append(
            {
                "name": name,
                "alias": None,
                "kind": kind,
                "position": position,
                "numbers": numbers,
            }
        )

    return rows


def _parse_flow_rows(text: str) -> list[dict]:
    """Разобрать «потоковый» текст по якорному регулярному выражению."""
    rows: list[dict] = []

    for match in ROW_RE.finditer(text):
        numbers = [
            float(value)
            for value in re.findall(
                r"\d+(?:\.\d+)?",
                match.group("nums"),
            )
        ]

        rows.append(
            {
                "name": match.group("name").strip(),
                "alias": match.group("alias"),
                "kind": match.group("kind").strip(),
                "position": match.group("position").strip(),
                "numbers": numbers,
            }
        )

    return rows


NUMBERED_RE = re.compile(r"^\s*\d+\.\s+(?P<body>.+)$")
NUMBERED_KIND_RE = re.compile(
    r"(?<![А-Яа-яЁё])"
    r"(?P<kind>станция|сц|скот\.?\s*дв|пог|хут|высел|сл|с|д)"
    r"(?P<dot>\.)?"
    r"(?=\s|$)",
    re.IGNORECASE,
)


def _parse_numbered_rows(text: str) -> list[dict]:
    """Разобрать строки вида «1. Название д. при речке 12 34»."""

    rows: list[dict] = []

    for line in text.splitlines():
        match = NUMBERED_RE.match(line.strip())

        if not match:
            continue

        body = match.group("body").strip()
        kind_match = NUMBERED_KIND_RE.search(body)

        if not kind_match:
            continue

        name = body[:kind_match.start()].strip(" ,;")

        if len(name) < 2:
            continue

        rest = body[kind_match.end():].strip(" ,;")
        position = rest

        if position.casefold().startswith("при"):
            position = position[3:].strip()

        else:
            lowered = position.casefold()
            marker = lowered.find(" при ")

            if marker >= 0:
                position = position[marker + 5:]

        numbers = [
            float(value)
            for value in re.findall(r"\d+(?:\.\d+)?", position)
        ]
        position_text = re.split(r"\d", position, maxsplit=1)[0]
        position_text = position_text.strip(" .,;")

        rows.append({
            "name": name,
            "alias": None,
            "kind": f"{kind_match.group('kind')}.",
            "position": position_text,
            "numbers": numbers,
        })

    return rows


def parse_snm(html: str) -> list[dict]:
    """Двухрежимный парсер pomnirod."""
    text = re.sub(r"<[^>]+>", " ", html)
    text = text.replace("&nbsp;", " ")
    text = unicodedata.normalize("NFKC", text)

    rows = _parse_pipe_rows(text)

    if len(rows) < 5:
        rows.extend(_parse_flow_rows(text))

    if not rows:
        rows = _parse_numbered_rows(text)

    return rows


def to_geojson(items: list[dict]) -> dict:
    features = []

    for item in items:
        if item.get("lat") is None or item.get("lon") is None:
            continue

        features.append(
            {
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
                    if key not in ("lat", "lon")
                },
            }
        )

    return {
        "type": "FeatureCollection",
        "features": features,
    }


def _empty_collection() -> dict:
    return {
        "type": "FeatureCollection",
        "features": [],
    }


# ─────────────────────── OSM и Nominatim ───────────────────────


def _overpass(query: str, timeout: int) -> dict:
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
            "Проверьте сеть или положите кэш osm_places_tver.json."
        ) from error


def fetch_modern_places() -> list[dict]:
    ensure_dirs()

    if OSM_CACHE_FILE.is_file():
        cached = _read_json(OSM_CACHE_FILE, {}) or {}
        elements = cached.get("elements")

        if elements:
            return elements

    
    query = """
    [out:json][timeout:300];
    area["ISO3166-2"="RU-TVE"]->.a;
    nwr(area.a)[place~"^(village|hamlet|town)$"];
    out center tags;
    """

    data = _overpass(query, timeout=300)
    _write_json(OSM_CACHE_FILE, data)

    return data.get("elements") or []


def _geocache() -> dict:
    global _GEOCACHE

    if _GEOCACHE is None:
        _GEOCACHE = _read_json(GEOCACHE_FILE, {}) or {}

    return _GEOCACHE


def _geocache_flush() -> None:
    global _GEOCACHE_DIRTY

    with _GEOCACHE_LOCK:
        if _GEOCACHE is not None and _GEOCACHE_DIRTY:
            _write_json(GEOCACHE_FILE, _GEOCACHE)
            _GEOCACHE_DIRTY = 0


def geocode(name: str) -> list[dict]:
    global _GEOCACHE_DIRTY

    cache = _geocache()
    key = normalize_name(name)

    if key in cache:
        return cache[key]

    params = {
        "q": f"{name}, Тверская область, Россия",
        "format": "jsonv2",
        "limit": 3,
        "countrycodes": "ru",
        "viewbox": "31.0,58.9,38.6,56.2",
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
                "display": item.get("display_name", ""),
            }
            for item in payload
        ]
    except (HttpError, KeyError, TypeError, ValueError) as error:
        _log(f"nominatim {name}: {error}")
        result = []

    with _GEOCACHE_LOCK:
        cache[key] = result
        _GEOCACHE_DIRTY += 1

        if _GEOCACHE_DIRTY >= _GEOCACHE_FLUSH_LIMIT:
            _write_json(GEOCACHE_FILE, cache)
            _GEOCACHE_DIRTY = 0

    time.sleep(1.1)
    return result


# ─────────────────────── загрузка pomnirod ───────────────────────


def _load_pomnirod(
    names: list[str],
    skip_fetch: bool,
) -> list[dict]:
    rows: list[dict] = []
    failures: list[str] = []

    for index, name in enumerate(names):
        _set_status(
            progress=2 + 20 * index / max(len(names), 1),
            message=f"СНМ (pomnirod): {name}",
        )

        if skip_fetch:
            cache = CACHE_DIR / f"{name}.html"

            if not cache.is_file():
                failures.append(
                    f"{name}: нет кэша raw_html/{name}.html"
                )
                _log(failures[-1])
                continue

            try:
                html = cache.read_text(encoding="utf-8")
            except OSError as error:
                failures.append(
                    f"{name}: кэш недоступен ({error})"
                )
                _log(failures[-1])
                continue
        else:
            url = uyezd_url(name)

            try:
                html = fetch_html(
                    url,
                    f"{name}.html",
                )
            except GhostMapError as error:
                failures.append(str(error))
                _log(failures[-1])
                continue

        parsed = parse_snm(html)

        for row in parsed:
            row["uyezd"] = name

        rows.extend(parsed)
        _log(
            f"{name}: распарсено {len(parsed)} НП; "
            f"всего накоплено {len(rows)}"
        )

    if not rows:
        raise GhostMapError(
            "pomnirod недоступен или не дал строк. "
            + (
                "Ошибки: " + "; ".join(failures)
                if failures
                else "Проверьте доступ к pomnirod.ru."
            )
        )

    return rows


# ─────────────────────── генерация ───────────────────────


def _validate_options(
    options: dict,
) -> tuple[str, list[str], bool, bool]:
    source = str(
        options.get("source") or "pomnirod"
    ).lower()

    if source not in VALID_SOURCES:
        raise GhostMapError(
            f"Неизвестный источник: {source}. "
            f"Допустимо: {', '.join(VALID_SOURCES)}."
        )

    requested = str(
        options.get("uyezd") or ""
    ).strip().lower()

    if requested:
        names = [
            name
            for name in UYEZDS
            if requested in name
        ]

        if not names:
            raise GhostMapError(
                f"Неизвестный уезд: {options.get('uyezd')}. "
                f"Доступны: {', '.join(UYEZDS)}."
            )
    else:
        names = list(UYEZDS)

    use_nominatim = bool(options.get("use_nominatim"))
    skip_fetch = bool(options.get("skip_fetch"))

    return source, names, use_nominatim, skip_fetch


def run_generation(options: dict | None = None) -> dict:
    """Полный прогон: fetch → parse → match → outputs."""
    options = dict(options or {})
    source, names, use_nominatim, skip_fetch = (
        _validate_options(options)
    )

    ensure_dirs()

    _log(
        f"СТАРТ генерации: источник={source}, "
        f"nominatim={use_nominatim}"
    )
    _set_status(
        progress=1,
        message=f"Загрузка источника: {source}",
    )

    all_rows = _load_pomnirod(names, skip_fetch)

    _log(
        f"POMNIROD: итог распарсено {len(all_rows)} НП "
        f"по уездам: {', '.join(names)}"
    )

    _set_status(
        progress=25,
        message=(
            f"Загружено НП: {len(all_rows)}. Загрузка OSM…"
        ),
    )

    modern: list[dict] = []

    for element in fetch_modern_places():
        tags = element.get("tags", {})
        name = tags.get("name")

        if not name:
            continue

        lat = (
            element.get("lat")
            or element.get("center", {}).get("lat")
        )
        lon = (
            element.get("lon")
            or element.get("center", {}).get("lon")
        )

        if lat is None or lon is None:
            continue

        modern.append(
            {
                "name": name,
                "lat": float(lat),
                "lon": float(lon),
                "place": tags.get("place", ""),
            }
        )

    _set_status(
        progress=40,
        message=(
            f"Современных НП OSM: {len(modern)}. "
            "Сопоставление…"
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

    try:
        for index, row in enumerate(all_rows):
            normalized = normalize_name(row["name"])
            candidates = by_name.get(normalized, [])
            hit = candidates[0] if candidates else None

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
                result = geocode(row["name"])
                geocoded += 1

                if result:
                    ghost.update(
                        lat=result[0]["lat"],
                        lon=result[0]["lon"],
                        match="nominatim",
                        modern_name=result[0]["display"],
                        approximate=True,
                    )

            ghosts.append(ghost)

            if ghost.get("lat") is None:
                unresolved.append(ghost)

            if use_nominatim and index % 10 == 0:
                _set_status(
                    progress=45 + 45 * index / max(total, 1),
                    message=(
                        f"Nominatim: {geocoded} из ~{total}"
                    ),
                )
    finally:
        _geocache_flush()

    _set_status(
        progress=92,
        message="Сохранение артефактов…",
    )

    places_geojson = to_geojson(matched)
    ghosts_geojson = to_geojson(ghosts)

    _write_json(PLACES_FILE, places_geojson)
    _write_json(GHOSTS_FILE, ghosts_geojson)

    with UNRESOLVED_FILE.open(
        "w",
        encoding="utf-8-sig",
        newline="",
    ) as handle:
        writer = csv.writer(
            handle,
            delimiter=";",
        )

        writer.writerow(
            [
                "уезд",
                "название",
                "альтернативное",
                "тип",
                "при",
                "жителей",
            ]
        )

        for row in unresolved:
            population = (
                row["numbers"][-2:]
                if len(row["numbers"]) >= 2
                else []
            )

            writer.writerow(
                [
                    row.get("uyezd", ""),
                    row["name"],
                    row.get("alias") or "",
                    row["kind"],
                    row["position"],
                    " + ".join(map(str, population)),
                ]
            )

    meta = {
        "generated_at": _now(),
        "source": source,
        "uyezds": names,
        "options": {
            "uyezd": options.get("uyezd"),
            "use_nominatim": use_nominatim,
            "skip_fetch": skip_fetch,
            "source": source,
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
                if item.get("match") == "nominatim"
            ),
        },
        "files": {
            "places": PLACES_FILE.name,
            "ghosts": GHOSTS_FILE.name,
            "unresolved": UNRESOLVED_FILE.name,
            "geocache": GEOCACHE_FILE.name,
        },
    }

    _write_json(META_FILE, meta)

    _log(
        "ГОТОВО: "
        f"НП={len(all_rows)}, совпало={len(matched)}, "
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
        _log(f"ОШИБКА: {error}")
        _set_status(
            running=False,
            state="failed",
            message=str(error)[:1000],
            finished_at=_now(),
            error=str(error)[:2000],
        )


def start_generation(options: dict | None = None) -> dict:
    options = dict(options or {})

    # Валидация до постановки в очередь:
    # невалидный запрос не должен становиться failed-задачей в фоне.
    _validate_options(options)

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
        _write_json(STATUS_FILE, _STATUS)

        _EXECUTOR.submit(
            _run_generation,
            options,
        )

    return {"task": "accepted"}


# ─────────────────────── чтение артефактов ───────────────────────


def read_outputs() -> dict:
    if not PLACES_FILE.is_file():
        raise FileNotFoundError(
            "Карта ещё не генерировалась: "
            "нет snm_1859_all.geojson."
        )

    return {
        "places": _read_json(
            PLACES_FILE,
            _empty_collection(),
        ),
        "ghosts": _read_json(
            GHOSTS_FILE,
            _empty_collection(),
        ),
        "meta": _read_json(META_FILE, {}) or {},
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
    return _read_json(META_FILE, {}) or {}


# ─────────────────────── отметки ───────────────────────


def read_marks() -> list[dict]:
    marks = _read_json(MARKS_FILE, []) or []
    return marks if isinstance(marks, list) else []


def add_marks(payload: dict | list[dict]) -> list[dict]:
    ensure_dirs()
    items = (
        payload
        if isinstance(payload, list)
        else [payload]
    )

    with _LOCK:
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
            except (TypeError, ValueError):
                raise ValueError(
                    "Нужны числовые lat и lon."
                ) from None

            if (
                not -90 <= lat <= 90
                or not -180 <= lon <= 180
            ):
                raise ValueError(
                    "Координаты вне допустимого диапазона."
                )

            marks.append(
                {
                    "id": (
                        f"mark-{int(time.time() * 1000)}"
                        f"-{len(marks)}"
                    ),
                    "name": name,
                    "lat": lat,
                    "lon": lon,
                    "note": (
                        str(item.get("note") or "").strip()
                        or None
                    ),
                    "created_at": _now(),
                }
            )

        _write_json(MARKS_FILE, marks)

    return marks


def delete_mark(mark_id: str) -> list[dict]:
    with _LOCK:
        marks = [
            mark
            for mark in read_marks()
            if mark.get("id") != mark_id
        ]

        _write_json(MARKS_FILE, marks)

    return marks


# ─────────────────────── дороги ───────────────────────


def _parse_bbox(
    value: str,
) -> tuple[float, float, float, float]:
    parts = [
        part.strip()
        for part in str(value).split(",")
    ]

    if len(parts) != 4:
        raise ValueError(
            "bbox должен содержать четыре числа."
        )

    try:
        first, second, third, fourth = (
            float(part) for part in parts
        )
    except ValueError:
        raise ValueError(
            "bbox должен содержать четыре числа."
        ) from None

    # Leaflet: south, west, north, east
    if first > 50:
        south, west, north, east = (
            first,
            second,
            third,
            fourth,
        )
    # Классический порядок: west, south, east, north
    else:
        west, south, east, north = (
            first,
            second,
            third,
            fourth,
        )

    if not (-180 <= west < east <= 180):
        raise ValueError(
            "Некорректный порядок долгот в bbox: "
            "ожидается west < east."
        )

    if not (-90 <= south < north <= 90):
        raise ValueError(
            "Некорректный порядок широт в bbox: "
            "ожидается south < north."
        )

    return west, south, east, north


def _overpass_to_geojson(data: dict) -> dict:
    features = []

    for element in data.get("elements") or []:
        tags = element.get("tags") or {}

        if (
            element.get("type") == "way"
            and element.get("geometry")
        ):
            coordinates = [
                [point["lon"], point["lat"]]
                for point in element["geometry"]
                if point.get("lon") is not None
                and point.get("lat") is not None
            ]

            if len(coordinates) < 2:
                continue

            features.append(
                {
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
                }
            )

        elif (
            element.get("type") == "node"
            and tags.get("place")
        ):
            lat = element.get("lat")
            lon = element.get("lon")

            if lat is None or lon is None:
                continue

            features.append(
                {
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
                }
            )

    return {
        "type": "FeatureCollection",
        "features": features,
    }


def roads(bbox: str) -> dict:
    west, south, east, north = _parse_bbox(bbox)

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

    payload = _overpass(query, timeout=60)
    result = _overpass_to_geojson(payload)
    result["meta"] = {
        "bbox": [west, south, east, north],
        "count": len(result["features"]),
    }

    _ROADS_CACHE.set(key, result)

    return result


__all__ = [
    "GenerationBusy",
    "GhostMapError",
    "ROOT",
    "UYEZDS",
    "VALID_SOURCES",
    "add_marks",
    "delete_mark",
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