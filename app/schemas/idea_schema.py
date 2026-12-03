"""Step 3: the post ideas the AI suggests, and the one the user picks."""
from __future__ import annotations

from pydantic import BaseModel, Field


class ContentIdea(BaseModel):
    """One content idea. Also what is stored with a post once the user has chosen it."""

    title: str = Field(max_length=160, description="Short idea title")
    description: str = Field(max_length=600, description="What the post is about, in two sentences")
    angle: str = Field(max_length=240, description="The approach or angle, 5-14 words")
    audience: str = Field(max_length=200, description="Who it is for")
    format: str = Field(
        max_length=60,
        description="Content format: educational, promotional, storytelling, tips, announcement, how-to, myth-busting, customer story ...",
    )
    why_it_works: str = Field(max_length=400, description="Why this idea could work for this brand and audience")


class IdeaSet(BaseModel):
    ideas: list[ContentIdea] = Field(description="3 to 5 clearly different ideas")


class CreativeDirection(BaseModel):
    direction: str = Field(description="A visual direction for the image, 2-4 sentences")


class CarouselSlide(BaseModel):
    headline: str = Field(description="Slide headline, at most 6 words")
    body: str = Field(default="", description="One short supporting line, at most 14 words (may be empty)")


class CarouselPlan(BaseModel):
    style: str = Field(description="ONE visual system shared by every slide: palette, background, typography, icon style")
    slides: list[CarouselSlide] = Field(description="3 to 5 slides: hook, content slides, call to action")
    alt_text: str = Field(default="", description="Short description of the carousel")
