"""
agents/schemas.py — Pydantic models for carousel_spec validation (ADR-005)

Mirrors the JSON structure consumed by carousel_tool.py's RENDERERS:
cover, comparison, list, table, checklist, banned, cta.

ContentStrategistAgent validates its Claude output against CarouselSpec
before handing it to CarouselGeneratorAgent.
"""

from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field, field_validator

Color = Literal["teal", "gold", "red", "blue", "accent"]


# ── Slide field groups ────────────────────────────────────────────────────────

class ComparisonSide(BaseModel):
    label: str
    value: str
    detail: str = ""
    detail2: str = ""


class ListItem(BaseModel):
    icon: str = "•"
    name: str
    desc: str = ""
    color: Color = "red"


class TableRow(BaseModel):
    num: str = ""
    name: str
    detail: str = ""
    badge: str = ""
    color: Color = "accent"


class ChecklistItem(BaseModel):
    main: str
    sub: str = ""


class BannedRow(BaseModel):
    icon: str = "•"
    name: str
    code: str = ""


# ── Slide types ────────────────────────────────────────────────────────────────

class CoverSlide(BaseModel):
    type: Literal["cover"] = "cover"
    pill: str = ""
    headline: str
    subheadline: str = ""
    cta: str = ""
    footer_note: str = ""


class ComparisonSlide(BaseModel):
    type: Literal["comparison"] = "comparison"
    title: str
    subtitle: str = ""
    left: ComparisonSide
    right: ComparisonSide
    warning: str = ""


class ListSlide(BaseModel):
    type: Literal["list"] = "list"
    title: str
    subtitle: str = ""
    subtitle_color: Color = "red"
    items: list[ListItem] = Field(min_length=1, max_length=5)
    note: str = ""


class TableSlide(BaseModel):
    type: Literal["table"] = "table"
    title: str
    subtitle: str = ""
    subtext: str = ""
    rows: list[TableRow] = Field(min_length=1, max_length=4)
    note: str = ""


class ChecklistSlide(BaseModel):
    type: Literal["checklist"] = "checklist"
    title: str
    subtitle: str = ""
    subtext: str = ""
    items: list[ChecklistItem] = Field(min_length=1, max_length=5)


class BannedSlide(BaseModel):
    type: Literal["banned"] = "banned"
    pill: str = ""
    title: str
    highlight: str = ""
    rows: list[BannedRow] = Field(min_length=1, max_length=5)
    footer: str = ""


class CtaSlide(BaseModel):
    type: Literal["cta"] = "cta"
    emoji: str = "💬"
    headline: str
    headline2: str = ""
    subtext: str = ""
    subtext2: str = ""
    cta_box: str = ""
    footer: str = ""


Slide = Annotated[
    Union[
        CoverSlide,
        ComparisonSlide,
        ListSlide,
        TableSlide,
        ChecklistSlide,
        BannedSlide,
        CtaSlide,
    ],
    Field(discriminator="type"),
]


# ── Top-level spec ────────────────────────────────────────────────────────────

class CarouselSpec(BaseModel):
    caption: str
    theme: Literal["teal", "gold", "red", "blue"] = "teal"
    hashtags: str = ""
    slides: list[Slide] = Field(min_length=4, max_length=8)

    @field_validator("slides")
    @classmethod
    def _check_endpoints(cls, v: list[Slide]) -> list[Slide]:
        if v[0].type != "cover":
            raise ValueError("first slide must be type='cover'")
        if v[-1].type != "cta":
            raise ValueError("last slide must be type='cta'")
        return v
