"""Архетипы кандидатов: что искать вместо сетки секторов.

Когда улик для гипотез нет, движок возвращал сетку 3×3 априорных
секторов. Это честно («мы не знаем, где»), но бесполезно: сектор
200×200 км не является подсказкой, куда смотреть.

Архетип — это **класс места**, который действительно можно искать:
«исчезнувшая деревня 8–15 дворов на лесной дороге с Т-образным
примыканием». Такой кандидат проверяется за час в исторической
карте и на спутнике, а сектор — нет.

Каждый архетип несёт:
- признаки, по которым его опознают на карте/спутнике;
- где искать в реестрах и списках населённых мест;
- приоритет районов (для Тверской: запад/северо-запад выше).

Архетип — это не точка и не утверждение, что такое место есть.
Это рабочая зона проверки с явной пометкой класса.
"""

from __future__ import annotations

from app.config import DEFAULT_REGION


# Типовой класс исчезнувшего поселения Нечерноземья.
SMALL_VILLAGE_HOUSES = (8, 20)

# Приоритет районов Тверской области по плотности исчезнувших
# малодворных деревень у лесных дорог. A — проверять первыми.
REGION_PRIORITIES = {
    "A": [
        {
            "name": "Селижаровский район",
            "why": "много мелких бывших деревень у лесных дорог; "
                   "смешанный лес и заболоченные участки",
        },
        {
            "name": "Осташковский район",
            "why": "высокая плотность исчезнувших деревень, лесной "
                   "ландшафт, старые деревни у трактов",
        },
        {
            "name": "Андреапольский район",
            "why": "очень много исчезнувших поселений; лес, камни, "
                   "пустоши; дороги через бывшие деревни",
        },
    ],
    "B": [
        {
            "name": "Кувшиновский район",
            "why": "типичный лесной фон, много бывших малодворных "
                   "поселений, остатки срубов у асфальта",
        },
        {
            "name": "Торопецкий район",
            "why": "старое заселение, много деревень 10–15 дворов, "
                   "современная дорога сохранила старую трассу",
        },
        {
            "name": "Западнодвинский район",
            "why": "опустевшие малодворные поселения у лесных дорог",
        },
    ],
    "C": [
        {
            "name": "Лихославльский район",
            "why": "среднетверский пейзаж, если дорога не глухая",
        },
        {
            "name": "Максатихинский район",
            "why": "лесные дороги и остатки малых деревень",
        },
        {
            "name": "Вышневолоцкий район",
            "why": "исчезнувшие поселения, но больше открытых полей",
        },
    ],
}

# Архетипы кандидатов. Каждый — класс локации, который ищут в
# исторических картах и на спутнике.
CANDIDATE_ARCHETYPES: tuple[dict, ...] = (
    {
        "id": "vanished_village_by_road",
        "label": "Исчезнувшая деревня на региональной лесной дороге",
        "match": (
            "современный асфальт идёт через лес, рядом небольшой съезд; "
            "на спутнике — поляна вдоль дороги"
        ),
        "sources": (
            "Менде/Шуберт, РККА, двухверстки/трёхверстки; списки "
            "населённых мест уезда; позже исчезла с карт Генштаба"
        ),
        "house_count": SMALL_VILLAGE_HOUSES,
        "signs": [
            "продолговатая поляна вдоль дороги",
            "прямоугольные пятна растительности",
            "бугры от подполий и тёмные провалы",
            "отдельные яблони, липы, сирень",
            "старые подъезды, обрывающиеся в лес",
        ],
        "check": (
            "найти малодворную деревню у дороги в лесной зоне; "
            "сверить трассу с современной; проверить урочище в реестрах"
        ),
    },
    {
        "id": "village_at_crossroads",
        "label": "Бывшая деревня у развилки или примыкания",
        "match": (
            "на старой карте деревня стоит у развилки; на современной "
            "спутниковой — прогалина, кустарник, пара фундаментов "
            "рядом с Т-образным примыканием"
        ),
        "sources": (
            "то же + дорожные указатели; ОКСМ/OSM вымершие топонимы; "
            "краеведческие списки урочищ"
        ),
        "house_count": SMALL_VILLAGE_HOUSES,
        "signs": [
            "Т-образное примыкание просёлка к асфальту",
            "просека/старый подъезд под прямым углом к дороге",
            "каменистая гряда вдоль обочины",
        ],
        "check": (
            "отфильтровать кандидатов по наличию примыкания у "
            "урочища; сверить угол съезда с кадром"
        ),
    },
    {
        "id": "linear_street_village",
        "label": "Деревня линейной посадки вдоль улицы",
        "match": (
            "современная дорога прошла по той же трассе либо чуть "
            "выше старой уличной линии; дворы стояли цепочкой"
        ),
        "sources": (
            "планы генерального межевания; трёхверстки; "
            "переписи 1859–1920"
        ),
        "house_count": (10, 30),
        "signs": [
            "цепочка небольших полян вдоль дороги, а не одна",
            "повторяющиеся прямоугольные контуры через 30–80 м",
            "липовые/яблоневые остатки между участками",
        ],
        "check": (
            "посмотреть план генмежевания: линейная улица; "
            "отметить на спутнике серию полян"
        ),
    },
    {
        "id": "outset_or_pochinok",
        "label": "Выселок или починок в 3–7 дворов",
        "match": (
            "не деревня, а одинокий выселок у дороги или в глубине "
            "урочища; на картах помечен точкой или маленьким квадратом"
        ),
        "sources": (
            "столыпинские выселки; починки по переписям; "
            "урочища в кадастре"
        ),
        "house_count": (3, 7),
        "signs": [
            "одна поляна с одним-двумя контурами",
            "колодезные кольца, фундамент сарая",
            "одиночное старое дерево среди молодого березняка",
        ],
        "check": (
            "искать не в списках деревень, а как урочище; "
            "проверить выселки поблизости от живой деревни"
        ),
    },
    {
        "id": "abandoned_homestead",
        "label": "Заброшенная усадьба/хутор с парком",
        "match": (
            "упорядоченные посадки, аллея, пруд или обсыпанный ров; "
            "обычно не у асфальта, а в 300–1500 м от него"
        ),
        "sources": (
            "владения по спискам помещиков; планы угодий; "
            "реестры памятников (часто без статуса)"
        ),
        "house_count": None,
        "signs": [
            "линейная аллея читается на спутнике",
            "прямоугольный пруд с дамбой",
            "фундаменты главного дома и флигелей",
        ],
        "check": (
            "искать по усадебным указателям и спискам владельцев; "
            "сверить с планами угодий"
        ),
    },
)

# Архетипы «исчезнувшей деревни» несовместимы с усадьбой: если в
# кадрах двухэтажный каменный дом, это не малодворное поселение.
ESTATE_EXCLUDED_ARCHETYPES = frozenset({
    "vanished_village_by_road",
    "village_at_crossroads",
    "linear_street_village",
    "outset_or_pochinok",
})


def _number(value, default=None):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default

    return result if result == result else default


def _bbox_or_none(bbox) -> dict | None:
    """Нормализовать уже разрешённый движком bbox (dict/list)."""

    if isinstance(bbox, dict):
        lat_min = _number(bbox.get("lat_min"))
        lat_max = _number(bbox.get("lat_max"))
        lon_min = _number(bbox.get("lon_min"))
        lon_max = _number(bbox.get("lon_max"))

        if lat_min is None or lat_max is None:
            return None

        return {
            "lat_min": min(lat_min, lat_max),
            "lat_max": max(lat_min, lat_max),
            "lon_min": lon_min,
            "lon_max": lon_max,
        }

    if isinstance(bbox, (list, tuple)) and len(bbox) >= 4:
        values = [_number(item) for item in bbox[:4]]

        if all(v is not None for v in values):
            return {
                "lat_min": min(values[0], values[1]),
                "lat_max": max(values[0], values[1]),
                "lon_min": min(values[2], values[3]),
                "lon_max": max(values[2], values[3]),
            }

    return None


def _region_bbox(context: dict) -> dict:
    """Априорный bbox для архетипов: регион/страна пользователя."""

    region = context.get("region") or DEFAULT_REGION

    if isinstance(region, dict):
        return {
            "lat_min": _number(region.get("lat_min"), DEFAULT_REGION[0]),
            "lat_max": _number(region.get("lat_max"), DEFAULT_REGION[1]),
            "lon_min": _number(region.get("lon_min"), DEFAULT_REGION[2]),
            "lon_max": _number(region.get("lon_max"), DEFAULT_REGION[3]),
        }

    if isinstance(region, (list, tuple)):
        values = [_number(item) for item in region[:4]]

        if len(values) >= 4 and all(v is not None for v in values):
            return {
                "lat_min": min(values[0], values[1]),
                "lat_max": max(values[0], values[1]),
                "lon_min": min(values[2], values[3]),
                "lon_max": max(values[2], values[3]),
            }

        if len(values) >= 2 and values[0] is not None:
            return {
                "lat_min": min(values[0], values[1]),
                "lat_max": max(values[0], values[1]),
                "lon_min": DEFAULT_REGION[2],
                "lon_max": DEFAULT_REGION[3],
            }

    return {
        "lat_min": DEFAULT_REGION[0],
        "lat_max": DEFAULT_REGION[1],
        "lon_min": DEFAULT_REGION[2],
        "lon_max": DEFAULT_REGION[3],
    }


def _house_count_hint(evidence: list[dict]) -> int | None:
    """Число дворов из улик (claim «12 дворов на старой карте»)."""

    for item in evidence or []:
        if not isinstance(item, dict):
            continue

        for source in (item.get("implies") or {}, item.get("details") or {}):
            value = source.get("house_count")

            try:
                count = int(value)
            except (TypeError, ValueError):
                continue

            if count > 0:
                return count

    return None


def _matches_count(archetype: dict, houses: int | None) -> bool:
    """Совместим ли архетип с известным числом дворов.

    Если дворы известны, несовместимые архетипы уходят вниз списка,
    а не исчезают: вдруг автор ошибся в источнике. Допуск в 4 двора
    сверху — потому что переписи разных лет расходятся.
    """

    if not houses:
        return True

    span = archetype.get("house_count")

    if not span:
        return True

    return span[0] - 2 <= houses <= span[1] + 4


def build(
    context: dict | None = None,
    evidence: list[dict] | None = None,
    limit: int = 5,
    bbox: dict | None = None,
) -> list[dict]:
    """Собрать архетипы-кандидаты вместо геометрической сетки.

    Возвращает список «рабочих зон проверки»: тип локации, где искать,
    признаки на карте/спутнике и приоритет районов. Ни одна запись не
    содержит координат — это классы, а не точки.

    ``bbox`` — уже разрешённый движком априор (с учётом страны съёмки).
    Если его нет, считаем по региону контекста.
    """

    context = context or {}
    evidence = evidence or []
    box = _bbox_or_none(bbox) or _region_bbox(context)
    houses = _house_count_hint(evidence)
    time_window = context.get("time_window")
    has_estate = any(
        isinstance(item, dict) and item.get("type") == "estate"
        for item in evidence
    )

    result = []

    for archetype in CANDIDATE_ARCHETYPES:
        if has_estate and archetype["id"] in ESTATE_EXCLUDED_ARCHETYPES:
            continue

        compatible = _matches_count(archetype, houses)
        span = archetype.get("house_count")

        if houses and span:
            count_note = (
                f" — совпадает с {houses} дворами по упоминанию"
                if compatible
                else f" — при упомянутых {houses} дворах маловероятен"
            )
        else:
            count_note = ""

        result.append({
            "rule_id": "P1",
            "statement": (
                f"Кандидат типа «{archetype['label']}»{count_note}"
            ),
            "cluster_id": f"archetype-{archetype['id']}",
            "region": [box["lat_min"], box["lat_max"]],
            "bbox": box,
            "time": list(time_window) if time_window else None,
            "narrowed": False,
            "band_label": "класс локации, не точка",
            "prior_odds": round(0.2 if compatible else 0.08, 4),
            "source_type": "archetype",
            "source_observed": archetype["label"],
            "archetype": archetype,
            "compatible": compatible,
            "_evidence": None,
        })

    result.sort(key=lambda item: (not item["compatible"], -item["prior_odds"]))

    return result[:limit]


def as_hypotheses(
    context: dict | None = None,
    evidence: list[dict] | None = None,
    limit: int = 5,
    bbox: dict | None = None,
    exclude: tuple[str, ...] | list[str] = (),
) -> list[dict]:
    """Архетипы в форме гипотезы движка — для дополнения досье.

    ``build`` отдаёт «сырые» архетипы (классы мест). Когда улики есть,
    но решающего якоря нет (уровень L0–L2), движок уже вернул узкую
    гипотезу, а классов мест не показал. Слой досье добирает их здесь,
    чтобы честный отказ содержал перечень «что искать», а не одну
    гипотезу. Формат повторяет scored-гипотезу движка (``support``,
    ``missing``, ``next_check`` и т.д.), но без геометрии и опоры на
    улики: архетип — это априорный класс, а не найденная точка.

    ``exclude`` — cluster_id уже присутствующих гипотез: их не
    дублируем (пустой кейс движок заполняет архетипами сам).
    """

    excluded = {item for item in exclude or () if item}
    hypotheses = []

    for seed in build(context, evidence, limit=limit, bbox=bbox):
        if seed["cluster_id"] in excluded:
            continue

        archetype = seed["archetype"]

        hypotheses.append({
            "statement": seed["statement"],
            "cluster_id": seed["cluster_id"],
            "confidence": seed["prior_odds"],
            "support": [],
            "contradict": [],
            "missing": [],
            "next_check": archetype.get("check") or (
                "сверить класс места с исторической картой уезда и спутником"
            ),
            "ll": 0.0,
            "ll_confidence": seed["prior_odds"],
            "contributions": [],
            "conflicts": [],
            "rule_id": "P1",
            "archetype": archetype,
            "band": {"narrowed": False, "label": seed["band_label"]},
            "region": seed["region"],
            "bbox": seed["bbox"],
            "time": seed["time"],
            "geometry": None,
            "narrowed": False,
            "band_label": seed["band_label"],
            "top1_eligible": False,
            "manual": False,
            "review": None,
            "source_type": "archetype",
            "source_observed": seed["source_observed"],
            "implies": {},
            "details": {},
            "hard_evidence": None,
            "orthogonal_groups": [],
            "compatible": seed["compatible"],
        })

    return hypotheses


def region_priority_note(context: dict | None = None) -> dict:
    """Приоритеты районов для текущего априора.

    Приоритеты районов применимы, только если априорный регион
    пересекается с Тверской областью (DEFAULT_REGION). Для региона
    вне неё таблица не применяется — районы это про Нечерноземье и
    конкретный априор пользователя.
    """

    context = context or {}
    base = _bbox_or_none(context.get("region")) or _bbox_or_none(DEFAULT_REGION)
    prior = _bbox_or_none(DEFAULT_REGION)

    def _overlaps(a: dict | None, b: dict | None) -> bool:
        if not a or not b:
            return False
        if a.get("lon_min") is None or b.get("lon_min") is None:
            return False
        return not (
            a["lat_max"] < b["lat_min"]
            or a["lat_min"] > b["lat_max"]
            or a["lon_max"] < b["lon_min"]
            or a["lon_min"] > b["lon_max"]
        )

    applies = bool(base and _overlaps(base, prior))

    return {
        "applies": applies,
        "regions": REGION_PRIORITIES if applies else {},
        "note": (
            "распределено по плотности исчезнувших малодворных "
            "поселений у лесных дорог; запад и северо-запад "
            "Тверской области вероятнее юго-востока"
            if applies
            else "регион вне Тверской области — приоритеты районов не применимы"
        ),
    }


__all__ = [
    "CANDIDATE_ARCHETYPES",
    "REGION_PRIORITIES",
    "SMALL_VILLAGE_HOUSES",
    "as_hypotheses",
    "build",
    "region_priority_note",
]
