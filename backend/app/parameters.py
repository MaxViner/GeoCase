"""Схема параметров анализа — единственный источник истины.

Модуль живёт в core-слое: его используют и API (эндпоинт схемы,
валидация запроса), и сервисы (какие этапы включать, какие модели
нужны). Фронтенд больше не хранит ручной список чекбоксов: он
рендерит форму из этой схемы.

У каждого параметра есть:
- id, тип, default и допустимые значения;
- stage — этап, который параметр включает (если это переключатель);
- stages — этапы, на вывод которых параметр влияет;
- affects_quality — влияет ли на качество поиска улик;
- requires_model — нужна ли для параметра локальная/внешняя модель;
- depends_on — параметр, без которого этот не имеет смысла;
- visible — показывать ли в интерфейсе (служебные/legacy скрыты).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


BOOL = "bool"
INT = "int"
ENUM = "enum"


@dataclass(frozen=True)
class Parameter:
    id: str
    kind: str
    default: Any
    label: str
    description: str
    group: str = "settings"
    stage: str | None = None
    stages: tuple[str, ...] = ()
    affects_quality: bool = False
    requires_model: bool = False
    visible: bool = True
    depends_on: str | None = None
    choices: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    minimum: int | None = None
    maximum: int | None = None
    step: int | None = None

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["choices"] = list(self.choices)
        payload["stages"] = list(self.stages)
        return payload


def _stage_parameter(
    *,
    parameter_id: str,
    label: str,
    description: str,
    stage: str | None = None,
    stages: tuple[str, ...] = (),
    affects_quality: bool = True,
    requires_model: bool = False,
    depends_on: str | None = None,
) -> Parameter:
    return Parameter(
        id=parameter_id,
        kind=BOOL,
        default=True,
        label=label,
        description=description,
        group="stages",
        stage=stage if stage is not None else parameter_id,
        stages=stages or ((stage or parameter_id),),
        affects_quality=affects_quality,
        requires_model=requires_model,
        depends_on=depends_on,
    )


PARAMETERS: tuple[Parameter, ...] = (
    _stage_parameter(
        parameter_id="metadata",
        label="Читать GPS и метаданные",
        description=(
            "Извлекает координаты, время съёмки и технические данные файла."
        ),
    ),
    _stage_parameter(
        parameter_id="speech",
        label="Распознавать речь",
        description=(
            "Преобразует речь в текст и ищет упоминания места."
        ),
        requires_model=True,
    ),
    _stage_parameter(
        parameter_id="audio_structure",
        label="Анализировать звуковую структуру",
        description=(
            "Находит тишину и заметно громкие участки. "
            "Не распознаёт конкретные звуки."
        ),
    ),
    _stage_parameter(
        parameter_id="frame_selection",
        label="Автоматически отбирать кадры",
        description=(
            "Скрининг всего видео на низком разрешении, затем тяжёлые "
            "модели работают только по информативным кадрам. Без этапа "
            "визуальный анализ берёт кадры равномерно, как раньше."
        ),
        affects_quality=True,
    ),
    _stage_parameter(
        parameter_id="ocr",
        label="Искать текст на кадрах",
        description=(
            "Подэтап визуального анализа: читает вывески, таблички, "
            "стелы, км-столбы и остановки по кропам найденных объектов."
        ),
        stage=None,
        stages=("visual_analysis",),
        requires_model=True,
        depends_on="visual_analysis",
    ),
    _stage_parameter(
        parameter_id="structure",
        label="Искать повторяющиеся кадры",
        description=(
            "Находит визуально похожие кадры и возможные повторы сцен."
        ),
    ),
    _stage_parameter(
        parameter_id="visual_analysis",
        label="Анализировать кадры",
        description=(
            "Метрики, семантика SegFormer, гео-улики Grounding DINO + "
            "SAM2, текст RapidOCR и анонимные лица за один проход."
        ),
        requires_model=True,
    ),
    _stage_parameter(
        parameter_id="place_profile",
        label="Строить профиль места",
        description=(
            "Дорога, геометрия кадров, ориентиры, одометрия и "
            "топологическая BEV-карта."
        ),
        requires_model=True,
    ),
    _stage_parameter(
        parameter_id="location_evidence",
        label="Искать место съёмки",
        description=(
            "Собирает GPS, адреса, бренды, язык и визуальный профиль "
            "в досье со страной и местами-кандидатами."
        ),
    ),
    _stage_parameter(
        parameter_id="summary",
        label="Составлять конспект",
        description=(
            "Выделяет темы, тезисы и выводы по речи, надписям и объектам."
        ),
    ),
    _stage_parameter(
        parameter_id="video_structure",
        label="Делить видео на разделы",
        description=(
            "Создаёт автоматические таймкоды с названиями разделов "
            "для навигации."
        ),
    ),
    _stage_parameter(
        parameter_id="location_prompt",
        label="Формировать поисковый промпт",
        description=(
            "AI собирает накопленные улики в готовое задание для "
            "геолокатора. Требует настроенного AI-провайдера."
        ),
        requires_model=True,
    ),
    _stage_parameter(
        parameter_id="map_localization",
        label="Привязка к карте и область поиска",
        description=(
            "Завершающая стадия: заполняет поля поиска (GPS, топонимы, "
            "км-столбы, полоса широт, дата) и выводит на карту точку "
            "съёмки либо область поиска с кандидатами и планом проверки. "
            "Поля можно править вручную и пересчитывать без повторного "
            "анализа видео."
        ),
    ),
    Parameter(
        id="max_frames",
        kind=INT,
        default=500,
        label="Бюджет кадров",
        description=(
            "Верхняя граница бюджета кадров для визуального анализа и "
            "профиля места. При включённом автоотборе это потолок, а не "
            "цель: система сама решает, сколько кадров нужно."
        ),
        group="settings",
        stages=("frame_selection", "visual_analysis", "place_profile"),
        affects_quality=True,
        minimum=1,
        maximum=2000,
        step=1,
    ),
    Parameter(
        id="language",
        kind=ENUM,
        default=None,
        label="Язык речи",
        description=(
            "Язык распознавания речи. «Автоматически» — определить "
            "по первым секундам."
        ),
        group="settings",
        stage=None,
        stages=("speech",),
        affects_quality=True,
        requires_model=True,
        choices=(
            {"value": None, "label": "Автоматически"},
            {"value": "ru", "label": "Русский"},
            {"value": "en", "label": "Английский"},
        ),
    ),
    Parameter(
        id="whisper_model",
        kind=ENUM,
        default="small",
        label="Модель Whisper",
        description=(
            "Компромисс между скоростью и качеством распознавания речи."
        ),
        group="settings",
        stage=None,
        stages=("speech",),
        affects_quality=True,
        requires_model=True,
        choices=(
            {"value": "tiny", "label": "tiny"},
            {"value": "base", "label": "base"},
            {"value": "small", "label": "small"},
            {"value": "medium", "label": "medium"},
        ),
    ),
    # Скрытые legacy-поля: нужны для чтения старых job.json и для
    # обратной совместимости API, но в интерфейсе не показываются.
    Parameter(
        id="scene_objects",
        kind=BOOL,
        default=True,
        label="Объекты и признаки места (legacy)",
        description="Старое имя визуального анализа.",
        group="legacy",
        stages=("visual_analysis",),
        visible=False,
    ),
    Parameter(
        id="faces",
        kind=BOOL,
        default=True,
        label="Лица (legacy)",
        description="Старое имя визуального анализа.",
        group="legacy",
        stages=("visual_analysis",),
        visible=False,
    ),
    Parameter(
        id="visual_profile",
        kind=BOOL,
        default=True,
        label="Визуальный профиль (legacy)",
        description="Старое имя визуального анализа.",
        group="legacy",
        stages=("visual_analysis",),
        visible=False,
    ),
    Parameter(
        id="road_geometry",
        kind=BOOL,
        default=True,
        label="Геометрия дороги (legacy)",
        description="Старое имя профиля места.",
        group="legacy",
        stages=("place_profile",),
        visible=False,
    ),
    Parameter(
        id="comprehension",
        kind=BOOL,
        default=True,
        label="Понимание (legacy)",
        description="Старое имя конспекта.",
        group="legacy",
        stages=("summary",),
        visible=False,
    ),
    Parameter(
        id="landmarks",
        kind=BOOL,
        default=True,
        label="Ориентиры (legacy)",
        description="Старое имя профиля места.",
        group="legacy",
        stages=("place_profile",),
        visible=False,
    ),
    Parameter(
        id="ai_prompt",
        kind=BOOL,
        default=True,
        label="AI-промпт (legacy)",
        description="Старое имя поискового промпта.",
        group="legacy",
        stages=("location_prompt",),
        visible=False,
    ),
)


BY_ID: dict[str, Parameter] = {
    item.id: item for item in PARAMETERS
}

VISIBLE: tuple[Parameter, ...] = tuple(
    item for item in PARAMETERS if item.visible
)

BY_STAGE: dict[str, Parameter] = {
    item.stage: item
    for item in PARAMETERS
    if item.stage
}

LEGACY_STAGE_PARAMETERS: dict[str, tuple[str, ...]] = {
    "visual_analysis": ("scene_objects", "faces", "visual_profile"),
    "place_profile": ("road_geometry", "landmarks"),
    "location_prompt": ("ai_prompt",),
}


def defaults(*, visible_only: bool = False) -> dict[str, Any]:
    items = VISIBLE if visible_only else PARAMETERS
    return {item.id: item.default for item in items}


def schema() -> dict[str, Any]:
    """JSON-схема для фронтенда: параметры и группы."""

    return {
        "version": 1,
        "parameters": [item.as_dict() for item in VISIBLE],
        "groups": [
            {"id": "stages", "label": "Этапы анализа"},
            {"id": "settings", "label": "Параметры анализа"},
        ],
    }


def validate(options: dict[str, Any]) -> dict[str, Any]:
    """Проверить значения и зависимости параметров.

    Возвращает нормализованный словарь. Несовместимая явная
    комбинация — ValueError (API превращает её в 400).
    """

    normalized = defaults()
    normalized.update(
        {
            key: value
            for key, value in (options or {}).items()
            if key in BY_ID
        }
    )

    for parameter in PARAMETERS:
        value = normalized.get(parameter.id)
        _check_value(parameter, value)

    for parameter in PARAMETERS:
        dependency = parameter.depends_on

        if not dependency:
            continue

        if normalized.get(parameter.id) and not normalized.get(dependency):
            raise ValueError(
                f"Параметр «{parameter.label}» несовместим с выключенным "
                f"«{BY_ID[dependency].label}»."
            )

    return normalized


def _check_value(parameter: Parameter, value: Any) -> None:
    if parameter.kind == BOOL:
        if not isinstance(value, bool):
            raise ValueError(
                f"Параметр «{parameter.label}» должен быть логическим."
            )

        return

    if parameter.kind == INT:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(
                f"Параметр «{parameter.label}» должен быть целым числом."
            )

        if parameter.minimum is not None and value < parameter.minimum:
            raise ValueError(
                f"Параметр «{parameter.label}» меньше минимума "
                f"{parameter.minimum}."
            )

        if parameter.maximum is not None and value > parameter.maximum:
            raise ValueError(
                f"Параметр «{parameter.label}» больше максимума "
                f"{parameter.maximum}."
            )

        return

    allowed = {choice.get("value") for choice in parameter.choices}

    if value not in allowed:
        raise ValueError(
            f"Параметр «{parameter.label}»: недопустимое значение "
            f"{value!r}."
        )


__all__ = [
    "BY_ID",
    "BY_STAGE",
    "LEGACY_STAGE_PARAMETERS",
    "PARAMETERS",
    "VISIBLE",
    "defaults",
    "schema",
    "validate",
]
