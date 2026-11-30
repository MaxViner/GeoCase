"""Справочник видов: ареалы птиц и деревьев.

Ареал — свойство вида, а не константа движка гипотез. Поэтому
широтные полосы живут здесь, рядом с подсказками BirdNET и
ботаническим классификатором. Контракт улик и движок читают их
отсюда, а не из зашитых чисел.
"""

from __future__ import annotations


# scientific name -> широтная полоса (lat_min, lat_max)
BIRD_RANGES: dict[str, tuple[float, float]] = {
    "Crex crex": (50.0, 62.0),
    "Oriolus oriolus": (48.0, 60.0),
    "Upupa epops": (44.0, 58.0),
    "Luscinia luscinia": (48.0, 62.0),
    "Cuculus canorus": (45.0, 66.0),
    "Alauda arvensis": (42.0, 66.0),
    "Motacilla alba": (40.0, 70.0),
    "Remiz pendulinus": (45.0, 57.0),
    "Acrocephalus paludicola": (48.0, 57.0),
}

DEFAULT_BIRD_RANGE = (54.0, 60.0)


# 10 видов умеренной полосы. range — полоса широт, months — феноокно
# (может быть None: дерево не даёт сезонной привязки), narrow —
# узкоареальный вид, который сильнее сужает поиск.
TREE_SPECIES: dict[str, dict] = {
    "Pinus sylvestris": {
        "label_ru": "сосна обыкновенная",
        "range": (48.0, 66.0),
        "months": None,
        "narrow": False,
        "note": "песчаные и сухие лесные почвы",
    },
    "Picea abies": {
        "label_ru": "ель европейская",
        "range": (50.0, 66.0),
        "months": None,
        "narrow": False,
        "note": "влажные тенистые леса",
    },
    "Betula pendula": {
        "label_ru": "берёза повислая",
        "range": (48.0, 68.0),
        "months": None,
        "narrow": False,
        "note": "широкий ареал, слабая улика",
    },
    "Populus tremula": {
        "label_ru": "осина",
        "range": (48.0, 66.0),
        "months": None,
        "narrow": False,
        "note": "смешанные и лиственные леса",
    },
    "Tilia cordata": {
        "label_ru": "липа мелколистная",
        "range": (48.0, 61.0),
        "months": [6, 7],
        "narrow": True,
        "note": "широколиственные леса и старые посадки",
    },
    "Quercus robur": {
        "label_ru": "дуб черешчатый",
        "range": (46.0, 60.0),
        "months": None,
        "narrow": True,
        "note": "юг лесной зоны, старые усадьбы",
    },
    "Salix alba": {
        "label_ru": "ива белая",
        "range": (45.0, 62.0),
        "months": None,
        "narrow": False,
        "note": "поймы и берега водоёмов",
    },
    "Acer platanoides": {
        "label_ru": "клён остролистный",
        "range": (48.0, 61.0),
        "months": None,
        "narrow": True,
        "note": "широколиственные леса и города",
    },
    "Populus nigra": {
        "label_ru": "тополь чёрный",
        "range": (45.0, 60.0),
        "months": None,
        "narrow": False,
        "note": "поймы крупных рек",
    },
    "Larix sibirica": {
        "label_ru": "лиственница сибирская",
        "range": (52.0, 68.0),
        "months": None,
        "narrow": True,
        "note": "северо-восток, холодные континентальные леса",
    },
}


def bird_range(scientific: str | None) -> list[float]:
    """Широтная полоса вида птицы."""

    low, high = BIRD_RANGES.get(
        str(scientific or ""),
        DEFAULT_BIRD_RANGE,
    )

    return [float(low), float(high)]


def tree_hint(scientific: str | None) -> dict | None:
    return TREE_SPECIES.get(str(scientific or ""))


def tree_range(scientific: str | None) -> list[float] | None:
    hint = tree_hint(scientific)

    if not hint:
        return None

    low, high = hint["range"]

    return [float(low), float(high)]


__all__ = [
    "BIRD_RANGES",
    "DEFAULT_BIRD_RANGE",
    "TREE_SPECIES",
    "bird_range",
    "tree_hint",
    "tree_range",
]
