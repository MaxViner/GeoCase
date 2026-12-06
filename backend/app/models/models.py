"""Pydantic-модели данных.

AnalyzeOptions описывает настройки анализа из формы загрузки,
Observation — одно сохранённое наблюдение (текст, время, источник,
артефакты), ReviewPatch — пользовательскую правку наблюдения.
Модели проверяют типы и не дают сохранить лишние поля.
"""

from typing import Any, Literal
from uuid import uuid4


from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    create_model,
    model_validator,
)

from app.core.parameters import BY_ID, PARAMETERS


def _annotation(parameter):
    if parameter.kind == "bool":
        return bool

    if parameter.kind == "int":
        return int

    values = tuple(
        choice["value"]
        for choice in parameter.choices
        if choice["value"] is not None
    )
    literal = Literal[values]

    if any(choice["value"] is None for choice in parameter.choices):
        return literal | None

    return literal


def _field(parameter):
    if parameter.kind == "int":
        return (
            _annotation(parameter),
            Field(
                default=parameter.default,
                ge=parameter.minimum,
                le=parameter.maximum,
            ),
        )

    return (_annotation(parameter), parameter.default)


def _validate_dependencies(self):
    """Отключить зависимый подэтап или объяснить конфликт.

    Если пользователь явно включил подэтап при выключенном этапе —
    это ошибка 400. Если подэтап просто остался по умолчанию —
    выключаем его молча, чтобы старые клиенты не ломались.
    """

    for parameter in PARAMETERS:
        dependency = parameter.depends_on

        if not dependency:
            continue

        if parameter.id not in self.model_fields_set:
            if not getattr(self, dependency):
                setattr(self, parameter.id, False)

            continue

        if getattr(self, parameter.id) and not getattr(self, dependency):
            raise ValueError(
                f"Параметр «{parameter.label}» несовместим с выключенным "
                f"«{BY_ID[dependency].label}»."
            )

    return self


AnalyzeOptions = create_model(
    "AnalyzeOptions",
    __config__=ConfigDict(extra="forbid"),
    __validators__={
        "validate_dependencies": model_validator(mode="after")(
            _validate_dependencies
        ),
    },
    **{
        parameter.id: _field(parameter)
        for parameter in PARAMETERS
    },
)



class Observation(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )



    id: str = Field(
        default_factory=lambda: uuid4().hex,
    )


    source: Literal[
        "technical",
        "metadata",
        "scene",
        "speech",
        "ocr",
        "audio_structure",
        "audio_event",
        "audio_profile",
        "audio_road",
        "audio_bird",
        "structure",
        "reappearance",
        "scene_objects",
        "faces",
        "visual_profile",
        "road_geometry",
        "location_evidence",
        "summary",
        "video_structure",
        "comprehension",
        "landmarks",
        "ai_prompt",
        "visual_analysis",
        "place_profile",
        "location_prompt",
        "map_localization",
        "map_area",
        "geo_match",
        "odometry",
        "bev",
    ]


    start: float = Field(
        default=0,
        ge=0,
        allow_inf_nan=False,
    )


    end: float = Field(
        default=0,
        ge=0,
        allow_inf_nan=False,
    )


    text: str
    corrected_text: str | None = None


    review: Literal[
        "unreviewed",
        "accepted",
        "rejected",
    ] = "unreviewed"


    artifact: str | None = None
    frame_artifact: str | None = None
    bbox: list[float] | None = None


    recognition_score: float | None = Field(
        default=None,
        ge=0,
        le=1,
        allow_inf_nan=False,
    )


    extractor: str
    data: dict[str, Any] = Field(
        default_factory=dict,
    )



class ReviewPatch(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )



    text: str = Field(
        max_length=20000,
    )


    review: Literal[
        "unreviewed",
        "accepted",
        "rejected",
    ]