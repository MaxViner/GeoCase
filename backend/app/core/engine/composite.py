"""Композитные улики: вывод из сочетания, а не из одного признака.

Отдельный кадр редко что-то доказывает. Сила — в сочетании: следы
бывшего поселения + дорога + число дворов со старой карты дают
архетип «малодворная исчезнувшая деревня у асфальта», которого нет
ни в одной из исходных улик по отдельности.

Такие производные улики не приходят извне и не подделываются в
стадиях: их выводит движок из уже собранного досье и добавляет в
него как улики нового типа. Дальше работают обычные правила.

Ключевое ограничение: композит — это **класс**, а не точка. Ни одна
композиция улик не имеет права поднять уровень точности: он
поднимается только решающими якорями (см. anchors.py).
"""

from __future__ import annotations

from app.core.engine.conclusions.evidence.clustering import GLOBAL_CLUSTER


# Тип производной улики: исчезнувшее поселение у дороги.
VILLAGE_SITE = "village_site"

# Архетип: набор признаков, которые должны сойтись, чтобы вывод
# считался состоявшимся, и текст, который этот вывод формулирует.
ARCHETYPES: tuple[dict, ...] = (
    {
        "id": "vanished_village_by_road",
        "evidence_type": "village_site",
        "label": "Исчезнувшая малодворная деревня у дороги",
        "statement": (
            "Исчезнувшая деревня у действующей дороги: следы застройки "
            "и придорожные изменения профиля"
        ),
        "requires_any": ("historical_remnant", "settlement_trace"),
        "requires_with": ("road_profile", "traffic_noise"),
        "boost_if_house_count": True,
        "prior_odds": 0.4,
        "next_check": (
            "проверить исторические карты уезда: малодворные деревни "
            "на лесной дороге; на спутнике искать поляну вдоль трассы "
            "и прямоугольные контуры"
        ),
        "method": (
            "1) список населённых мест уезда: малодворные деревни; "
            "2) отобрать стоявшие у дороги и в лесной зоне; "
            "3) спутник: заросшая поляна, бугры, отдельные плодовые "
            "деревья; "
            "4) сверить трассу: современный асфальт по старой улице "
            "или рядом; "
            "5) реестры исчезнувших топонимов и названия урочищ."
        ),
        "look_for": (
            "продолговатая поляна вдоль дороги; прямоугольные пятна "
            "растительности; бугры от подполий; тёмные провалы; "
            "старые подъезды, обрывающиеся в лес; сирень, крапива, "
            "ивняк, единичные яблони"
        ),
    },
    {
        "id": "road_realignment",
        "evidence_type": "road_realignment",
        "label": "Изменение трассы дороги",
        "statement": (
            "Современная дорога прошла по краю или поверх старой "
            "уличной линии"
        ),
        "requires_any": ("road_profile",),
        "requires_with": ("historical_remnant", "settlement_trace"),
        "boost_if_house_count": False,
        "prior_odds": 0.25,
        "next_check": (
            "сверить современную трассу с трехверсткой/генштабом: "
            "ищутся смещения до 100–200 м и насыпи"
        ),
        "method": (
            "1) наложить старую карту на современную спутниковую; "
            "2) найти участки с расхождением трасс; "
            "3) проверить, где старая улица упирается в лес."
        ),
        "look_for": (
            "насыпь или выемка вдоль асфальта; обрывающийся в лес "
            "старый подъезд; просека, не совпадающая с современной "
            "дорогой"
        ),
    },
)

# Диапазон дворов, характерный для исчезнувшей малодворной деревни
# Нечерноземья. Вне его архетип не утверждается: 12 дворов — это
# починки и выселки, 200 — волостное село, которое редко исчезает
# бесследно.
SMALL_SETTLEMENT_MAX_HOUSES = 30


def _number(value, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default

    return result if result == result else default


def _by_type(evidence: list[dict]) -> dict[str, list[dict]]:
    result: dict[str, list[dict]] = {}

    for item in evidence or []:
        if not isinstance(item, dict):
            continue

        result.setdefault(str(item.get("type") or ""), []).append(item)

    return result


def _strongest(items: list[dict]) -> dict | None:
    if not items:
        return None

    return max(items, key=lambda item: _number(item.get("weight"), 0.0))


def _house_count(by_type: dict) -> int | None:
    """Число дворов со старой карты, если оно прозвучало в речи/OCR.

    Источник — claim `house_count_on_old_map_mentioned`, который
    попадает в досье как текстовая улика или в details исторической
    улики.
    """

    for item in [*by_type.get("historical_remnant", []),
                 *by_type.get("settlement_trace", []),
                 *by_type.get("text", []),
                 *by_type.get("place_name", [])]:
        details = item.get("details") or {}
        implies = item.get("implies") or {}

        for source in (details, implies):
            value = source.get("house_count")

            try:
                count = int(value)
            except (TypeError, ValueError):
                continue

            if count > 0:
                return count

    return None


def derive(evidence: list[dict], cluster_id: str = GLOBAL_CLUSTER) -> list[dict]:
    """Порождать композитные улики из уже собранных.

    Возвращает только новые улики: исходный список не меняется.
    Композит не должен дублировать то, что уже сказал stronger
    одиночный признак, поэтому каждый архетип проверяет условие
    «несколько каналов одновременно».
    """

    by_type = _by_type(evidence)
    existing = set(by_type)
    houses = _house_count(by_type)
    result = []

    for archetype in ARCHETYPES:
        if archetype["id"] in existing:
            continue

        primary = _strongest([
            item
            for name in archetype["requires_any"]
            for item in by_type.get(name, [])
        ])
        companion = _strongest([
            item
            for name in archetype["requires_with"]
            for item in by_type.get(name, [])
        ])

        if primary is None or companion is None:
            continue

        weight = min(
            0.9,
            max(
                0.05,
                0.5
                * (_number(primary.get("weight"), 0.3)
                   + _number(companion.get("weight"), 0.3))
                + (
                    0.15
                    if archetype["boost_if_house_count"] and houses
                    else 0.0
                ),
            ),
        )

        result.append({
            "type": archetype.get("evidence_type", archetype["id"]),
            "kind": archetype["id"],
            "cluster_id": cluster_id,
            "observed": (
                f"{archetype['label']}: "
                f"{primary.get('observed', '')[:80]} + "
                f"{companion.get('observed', '')[:80]}"
            )[:500],
            "implies": {
                "region": (
                    (primary.get("implies") or {}).get("region")
                    or (companion.get("implies") or {}).get("region")
                ),
                "house_count": houses,
                "archetype": archetype["id"],
                "notes": archetype["statement"],
            },
            "weight": round(weight, 3),
            "orthogonal_group": "site",
            "next_check": archetype["next_check"],
            # Композитные улики — это вывод, а не наблюдение: помечаем,
            # чтобы отчёт не выдавал их за прямой признак кадра.
            "derived": True,
            "derived_from": [
                primary.get("type"),
                companion.get("type"),
            ],
        })

    return result


def describe(archetype_id: str) -> dict:
    """Полное описание архетипа для отчёта и методики поиска."""

    for archetype in ARCHETYPES:
        if archetype["id"] == archetype_id:
            return archetype

    return {}


__all__ = [
    "ARCHETYPES",
    "SMALL_SETTLEMENT_MAX_HOUSES",
    "VILLAGE_SITE",
    "derive",
    "describe",
]
