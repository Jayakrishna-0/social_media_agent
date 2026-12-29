"""Brand profile (learned once from the user's website) and the daily posting agent's settings."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.input_schema import Platform, VideoStyle, VideoVoice
from app.schemas.post_schema import utcnow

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
        description="5-8 recurring post themes for this brand, each 3-8 words, each backed by at least two key_facts",
    )
    key_facts: list[str] = Field(
        default_factory=list,
        description="Up to 25 short, specific facts stated on the website (features, numbers, customers, use cases, "
        "guarantees) that posts may use; as many as the website supports",
    )
    notes: list[str] = Field(
        default_factory=list,
        description="Short notes for the owner: where the website contradicts itself, and what is missing for posts "
        "(e.g. 'no customer stories found')",
    )


class GenerateRequest(BaseModel):
    """The Feed's "make posts" panel: which brand, what media, where, and when they should go out."""

    model_config = ConfigDict(extra="forbid")

    brand_id: str = Field(min_length=1, max_length=64)
    media: Literal["image", "video", "image_video", "text"] = "image"
    video_seconds: int = Field(default=5, ge=5, le=60, description="Video length when media includes a video")
    video_style: Optional[VideoStyle] = None  # None = the server default (VIDEO_STYLE)
    video_voice: Optional[VideoVoice] = None  # None = the server default; "none" = no voice-over
    video_sfx: bool = False  # sound effects (whoosh, pop, click)
    platforms: list[Platform] = Field(default_factory=lambda: [Platform.LINKEDIN], min_length=1)
    post_times: list[datetime] = Field(min_length=1, max_length=3, description="When each post should go out (one post per time)")
    suggestion: Optional[str] = Field(default=None, max_length=600, description="Optional direction for the AI")

    @field_validator("platforms")
    @classmethod
    def _dedupe(cls, v: list[Platform]) -> list[Platform]:
        return list(dict.fromkeys(v))


class DraftTextEdit(BaseModel):
    """The user's own words for one platform of a draft."""

    model_config = ConfigDict(extra="forbid")

    platform: Platform
    text: str = Field(min_length=1, max_length=4096)


class RegenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suggestion: Optional[str] = Field(default=None, max_length=600, description="What to change, in the user's words")


class ScheduleDraftRequest(BaseModel):
    """Feed "When?", as on the Create page. Times without an offset are India time (Asia/Kolkata).

    * once:   ``when`` (required, in the future) -> this draft is posted once at that time;
    * repeat: ``repeat`` = hourly / every_6_hours / every_12_hours / daily, optional ``when`` (start;
      empty = post this draft now) and ``end`` -> this draft is the first post, then a fresh post
      goes out on that rhythm until ``end``.
    """
    model_config = ConfigDict(extra="forbid")

    when: Optional[datetime] = None
    repeat: Optional[Literal["hourly", "every_6_hours", "every_12_hours", "daily"]] = None
    end: Optional[datetime] = None
    # the Feed's "Make" choice when it was scheduled: only that part of the draft goes out (None = all of it)
    media: Optional[Literal["image", "video", "image_video", "text"]] = None


class PostNowRequest(BaseModel):
    """Feed "Post now": ``media`` as in ``ScheduleDraftRequest``."""
    model_config = ConfigDict(extra="forbid")

    media: Optional[Literal["image", "video", "image_video", "text"]] = None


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
        return _clean_list(v, 30, 240)


class BrandProfile(BrandFields):
    model_config = ConfigDict(extra="ignore")

    brand_id: str
    user_id: str
    # The Composio user id this brand's accounts are connected under. None for the default brand,
    # which uses the user's own id (so connections made before brands existed keep working).
    composio_user_id: Optional[str] = None
    is_default: bool = False
    theme_color: Optional[str] = None  # from the website, for posters
    logo_urls: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    analyzed_at: Optional[datetime] = None
    pillar_cursor: int = 0  # the Feed rotates through the content pillars


class AnalyzeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    website: str = Field(min_length=3, max_length=500)
    # The user chose "Use web search results" after the site blocked reading: draft from search snippets instead.
    use_search: bool = False


class AnalyzeResponse(BaseModel):
    """A filled-in draft: nothing is saved until the user saves the form."""

    draft: BrandFields
    theme_color: Optional[str] = None
    logo_urls: list[str] = Field(default_factory=list)
    source: Literal["website", "search"] = "website"  # "search": drafted from web search results, check it
    notes: list[str] = Field(default_factory=list)  # conflicts on the site, missing material (shown to the user)
    pages_read: list[str] = Field(default_factory=list)  # the site's pages the draft was made from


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
