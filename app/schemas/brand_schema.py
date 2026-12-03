"""Brand profile (learned once from the user's website) and the daily posting agent's settings."""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.input_schema import ImageMode, Platform
from app.schemas.post_schema import utcnow

_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _clean_list(values: list[str], limit: int, max_len: int) -> list[str]:
    out: list[str] = []
    for v in values:
        v = " ".join(str(v).split())[:max_len]
        if v and v.lower() not in (o.lower() for o in out):
            out.append(v)
    return out[:limit]


class BrandAnalysis(BaseModel):
    """What the AI reads off the website (the user reviews and edits it before saving)."""

    name: str = Field(description="The brand or product name")
    product: str = Field(description="What it sells or does, in 1-2 plain sentences")
    audience: str = Field(description="Who buys or uses it, in one sentence")
    voice: str = Field(description="How the brand sounds, e.g. 'friendly, plain-spoken, a little playful'")
    competitors: list[str] = Field(default_factory=list, description="2-5 likely competitors or alternatives (names only)")
    content_pillars: list[str] = Field(
        default_factory=list,
        description="4-6 recurring post themes for this brand, each 3-8 words (e.g. 'customer time savings')",
    )
    key_facts: list[str] = Field(
        default_factory=list,
        description="3-8 short facts stated on the website (features, numbers, guarantees) that posts may use",
    )


class AgentSettings(BaseModel):
    """The daily posting agent: makes tomorrow's posts each evening for the user to keep or skip."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    auto_post: bool = False  # true: posts go into the queue without review
    posts_per_day: int = Field(default=1, ge=1, le=3)
    post_times: list[str] = Field(default_factory=lambda: ["10:00"], description="HH:MM in the user's timezone, one per post")
    platforms: list[Platform] = Field(default_factory=lambda: [Platform.LINKEDIN], min_length=1)
    image_mode: ImageMode = ImageMode.AUTO  # auto = design a poster; none = text-only posts
    generate_at: str = "20:00"  # when tomorrow's posts are made
    timezone: str = "Asia/Kolkata"

    @field_validator("post_times")
    @classmethod
    def _times(cls, v: list[str]) -> list[str]:
        times = sorted({t.strip() for t in v if t.strip()})
        bad = [t for t in times if not _TIME.match(t)]
        if bad:
            raise ValueError(f"Times must be HH:MM (24-hour): {bad}")
        if not times:
            raise ValueError("Give at least one posting time")
        return times[:3]

    @field_validator("generate_at")
    @classmethod
    def _generate_at(cls, v: str) -> str:
        if not _TIME.match(v.strip()):
            raise ValueError("generate_at must be HH:MM (24-hour)")
        return v.strip()

    @field_validator("platforms")
    @classmethod
    def _dedupe(cls, v: list[Platform]) -> list[Platform]:
        return list(dict.fromkeys(v))

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Unknown timezone: {v}") from exc
        return v


class BrandFields(BaseModel):
    """The editable part of a brand profile."""

    model_config = ConfigDict(extra="forbid")

    website_url: Optional[str] = Field(default=None, max_length=500)
    name: str = Field(min_length=1, max_length=120)
    product: str = Field(default="", max_length=600)
    audience: str = Field(default="", max_length=400)
    voice: str = Field(default="", max_length=300)
    competitors: list[str] = Field(default_factory=list)
    content_pillars: list[str] = Field(default_factory=list)
    key_facts: list[str] = Field(default_factory=list)
    avoid: str = Field(default="", max_length=600, description="Things posts must never say or claim")
    use_in_posts: bool = True  # every post and schedule is written as this brand
    agent: AgentSettings = Field(default_factory=AgentSettings)

    @field_validator("competitors")
    @classmethod
    def _competitors(cls, v: list[str]) -> list[str]:
        return _clean_list(v, 8, 80)

    @field_validator("content_pillars")
    @classmethod
    def _pillars(cls, v: list[str]) -> list[str]:
        return _clean_list(v, 8, 120)

    @field_validator("key_facts")
    @classmethod
    def _facts(cls, v: list[str]) -> list[str]:
        return _clean_list(v, 12, 240)


class BrandProfile(BrandFields):
    model_config = ConfigDict(extra="ignore")

    user_id: str
    theme_color: Optional[str] = None  # from the website, for posters
    logo_urls: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    analyzed_at: Optional[datetime] = None
    # agent bookkeeping (not editable)
    last_planned_for: Optional[date] = None  # the day whose posts were last made
    pillar_cursor: int = 0  # rotates through the content pillars


class AnalyzeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    website: str = Field(min_length=3, max_length=500)


class AnalyzeResponse(BaseModel):
    """A filled-in draft: nothing is saved until the user saves the form."""

    draft: BrandFields
    theme_color: Optional[str] = None
    logo_urls: list[str] = Field(default_factory=list)


def brand_brief(profile: BrandProfile) -> str:
    """The brand as a compact block for writing prompts."""
    lines = [f"Brand: {profile.name}"]
    if profile.website_url:
        lines.append(f"Website: {profile.website_url}")
    if profile.product:
        lines.append(f"What it offers: {profile.product}")
    if profile.audience:
        lines.append(f"Audience: {profile.audience}")
    if profile.voice:
        lines.append(f"Brand voice: {profile.voice}")
    if profile.key_facts:
        lines.append("Facts the brand states (the only product claims allowed):\n" + "\n".join(f"- {f}" for f in profile.key_facts))
    if profile.competitors:
        lines.append("Competitors (never name or criticise them in posts): " + ", ".join(profile.competitors))
    if profile.avoid:
        lines.append(f"Never say or claim: {profile.avoid}")
    return "\n".join(lines)
