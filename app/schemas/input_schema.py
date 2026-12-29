"""User-facing input models shared by Mode A and Mode B."""
from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.tools.website_tools import find_url
from app.schemas.idea_schema import ContentIdea
from app.utils.aspects import UnknownImageFormatError, normalize_formats
from app.utils.image_models import REMOVED_PROVIDERS, ImageChoiceError, normalize_selection


class Platform(str, Enum):
    LINKEDIN = "linkedin"
    WHATSAPP = "whatsapp"
    INSTAGRAM = "instagram"
    TWITTER = "twitter"
    FACEBOOK = "facebook"  # Facebook Pages the user manages (Meta does not let apps post into groups)
    SLACK = "slack"  # Slack channels


# Platforms that post into places the user picks from a list the connected account returns (like WhatsApp
# groups): Facebook Pages and Slack channels. Their picks travel as "<platform>:<id>" in ``channel_ids``.
CHANNEL_PLATFORMS = (Platform.FACEBOOK, Platform.SLACK)


def channel_key(platform: "Platform | str", destination_id: str) -> str:
    return f"{Platform(platform).value}:{destination_id}"


def split_channel_key(key: str) -> tuple[Platform, str]:
    """"slack:C0123" -> (Platform.SLACK, "C0123"). Raises ValueError for anything else."""
    platform, sep, destination_id = (key or "").partition(":")
    if not sep or not destination_id.strip():
        raise ValueError(f"'{key}' is not '<platform>:<id>'")
    try:
        parsed = Platform(platform.strip().lower())
    except ValueError as exc:
        raise ValueError(f"'{platform}' is not a platform") from exc
    if parsed not in CHANNEL_PLATFORMS:
        raise ValueError(f"{parsed.value} has no channels to pick")
    return parsed, destination_id.strip()


def clean_channel_ids(values: list[str]) -> list[str]:
    """Validated, de-duplicated "<platform>:<id>" keys."""
    cleaned: list[str] = []
    for value in values or []:
        if not value or not value.strip():
            continue
        platform, destination_id = split_channel_key(value.strip())
        if len(destination_id) > 200:
            raise ValueError("Channel id too long")
        cleaned.append(channel_key(platform, destination_id))
    return list(dict.fromkeys(cleaned))


def channels_for(platform: "Platform", keys: list[str]) -> list[str]:
    """The destination ids picked for one platform."""
    out = []
    for key in keys or []:
        try:
            p, destination_id = split_channel_key(key)
        except ValueError:
            continue
        if p == platform:
            out.append(destination_id)
    return out


class InputType(str, Enum):
    TOPIC = "TOPIC"
    SCRIPT = "SCRIPT"
    TEXT = "TEXT"
    IMAGE = "IMAGE"
    TEXT_AND_IMAGE = "TEXT_AND_IMAGE"
    WEBSITE = "WEBSITE"  # a post about a website the user linked or named


class ImageMode(str, Enum):
    AUTO = "auto"  # reuse an uploaded image if present, otherwise generate one
    GENERATE = "generate"  # always generate (an uploaded image is kept as reference only when asked)
    REUSE_UPLOADED = "reuse_uploaded"
    NONE = "none"


# Video styles: "launch" = saas-launch-motion film; the others = saas-social-posts formats
# (F1 capability drop, F2 micro-loop, F3 use-case story; "social" lets Claude pick).
VideoStyle = Literal["social", "capability_drop", "micro_loop", "use_case", "launch"]

# Narration voices for videos (Gemini TTS prebuilt voices). "none" = no voice-over.
VideoVoice = Literal[
    "Charon", "Kore", "Puck", "Aoede", "Fenrir", "Leda", "Zephyr", "Orus", "none",
]


RETIRED_PREFERENCES = frozenset({"design_tier", "image_shape"})


class ContentPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _drop_retired_fields(cls, data):
        # Posts saved by older versions carry settings that no longer exist; ignore them so those posts still load.
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if k not in RETIRED_PREFERENCES}
        return data

    tone: str = Field(default="professional", max_length=60)
    audience: Optional[str] = Field(default=None, max_length=200)
    language: str = Field(default="English", max_length=40)
    max_words: int = Field(default=220, ge=40, le=600)
    include_hashtags: bool = True
    max_hashtags: int = Field(default=5, ge=0, le=10)
    emoji_level: Literal["none", "minimal", "moderate"] = "minimal"
    call_to_action: Optional[str] = Field(default=None, max_length=200)
    # "promotional": ad copy and ad creative that sell; "informative": educational post.
    post_style: Literal["promotional", "informative"] = "promotional"
    # A real offer to feature, e.g. "20% off until Sunday". Never invented when empty.
    offer: Optional[str] = Field(default=None, max_length=200)
    image_mode: ImageMode = ImageMode.AUTO
    # "poster": designed graphic with headline, key points and the website; "illustration": picture without text.
    # poster = Ad creative; illustration: no text; infographic: structured information graphic; carousel: several slides.
    image_style: Literal["poster", "illustration", "infographic", "carousel"] = "poster"
    allow_post_without_image: bool = True
    # Motion-graphics video written by Claude Code and rendered locally (takes several minutes).
    video_mode: Literal["none", "generate"] = "none"
    video_aspect: Literal["16x9", "9x16", "1x1"] = "16x9"
    video_max_seconds: int = Field(default=5, ge=5, le=60)  # 5 s default: short clips for feeds
    video_voice: Optional[VideoVoice] = None  # None = the server default (VIDEO_VOICE)
    video_style: Optional[VideoStyle] = None  # None = the server default (VIDEO_STYLE)
    video_sfx: Optional[bool] = None  # sound effects; None = the server default (VIDEO_SFX)
    # When a post has both an image and a video (LinkedIn and X allow only one of them per post):
    #   both      = the video post, then a second post with the image (Instagram/WhatsApp: both too)
    #   reply     = like both, but on X the image goes in a reply under the video post (a thread)
    #   alternate = scheduled runs take turns: one run posts the video, the next the image (only that one is made)
    #   video_only / image_only are set by the scheduler for one alternate run, not chosen directly
    media_mix: Literal["both", "reply", "alternate", "video_only", "image_only"] = "both"
    # Mode A only: publish a user supplied script without rewriting it.
    use_script_verbatim: bool = False
    # Picture format per platform, e.g. {"instagram": "story"}; a missing platform uses its default
    # (see app/utils/aspects.py PLATFORM_IMAGE_CONFIG).
    image_formats: dict[str, str] = Field(default_factory=dict)
    # Step 3 / Step 5: the campaign and the idea the user chose (the writer follows them).
    objective: Optional[str] = Field(default=None, max_length=300)
    product: Optional[str] = Field(default=None, max_length=300)
    idea: Optional[ContentIdea] = None
    # Step 5: write the text first and make the picture after the user approved the text.
    stage_images: bool = False
    creative_direction: Optional[str] = Field(default=None, max_length=1200)  # the visual direction the user last used
    # The image model for this post (see GET /api/posts/image-providers); both empty = the server default.
    image_provider: Optional[str] = None
    image_model: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def _drop_removed_provider(cls, data):
        """A saved post or schedule that chose a provider that no longer exists keeps loading and uses the server default."""
        if isinstance(data, dict) and str(data.get("image_provider") or "").lower() in REMOVED_PROVIDERS:
            data = {**data, "image_provider": None, "image_model": None}
        return data

    @model_validator(mode="after")
    def _check_image_model(self):
        try:
            self.image_provider, self.image_model = normalize_selection(self.image_provider, self.image_model)
        except ImageChoiceError as exc:
            raise ValueError(str(exc)) from exc
        return self

    @field_validator("image_formats")
    @classmethod
    def _check_formats(cls, value: dict[str, str]) -> dict[str, str]:
        try:
            return normalize_formats(value)
        except UnknownImageFormatError as exc:
            raise ValueError(str(exc)) from exc


class PostRequest(BaseModel):
    """Validated Mode A request (also reused internally for scheduled runs)."""

    model_config = ConfigDict(extra="forbid")

    topic: Optional[str] = Field(default=None, max_length=300)
    script: Optional[str] = Field(default=None, max_length=6000)
    text: Optional[str] = Field(default=None, max_length=6000)
    website: Optional[str] = Field(
        default=None,
        max_length=500,
        description="A website to post about: a link (https://...), a domain (example.com) or a name (\"the Stripe website\")",
    )
    # The website blocked automated reading and the user chose "Use web search results": the post is written from
    # search result snippets about the site instead of its pages.
    website_from_search: bool = False
    uploaded_image: Optional[str] = Field(default=None, description="Stored upload filename (not a path)")
    platforms: list[Platform] = Field(default_factory=lambda: [Platform.LINKEDIN], min_length=1)
    whatsapp_group_ids: list[str] = Field(default_factory=list)
    # Facebook Pages / Slack channels as "<platform>:<id>"; none for a platform = every selected, enabled one
    channel_ids: list[str] = Field(default_factory=list)
    preferences: ContentPreferences = Field(default_factory=ContentPreferences)
    # Stop before publishing so the user can approve the post and image (one-time posts only;
    # scheduled runs always publish on their own).
    require_approval: bool = False

    @field_validator("topic", "script", "text", "website")
    @classmethod
    def _strip(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v = v.strip()
        return v or None

    @field_validator("platforms")
    @classmethod
    def _dedupe_platforms(cls, v: list[Platform]) -> list[Platform]:
        return list(dict.fromkeys(v))

    @field_validator("whatsapp_group_ids")
    @classmethod
    def _clean_groups(cls, v: list[str]) -> list[str]:
        cleaned = [g.strip() for g in v if g and g.strip()]
        for g in cleaned:
            if len(g) > 200:
                raise ValueError("WhatsApp group id too long")
        return list(dict.fromkeys(cleaned))

    @field_validator("channel_ids")
    @classmethod
    def _clean_channels(cls, v: list[str]) -> list[str]:
        return clean_channel_ids(v)

    @field_validator("uploaded_image")
    @classmethod
    def _bare_filename(cls, v: Optional[str]) -> Optional[str]:
        if v and ("/" in v or "\\" in v or ".." in v):
            raise ValueError("uploaded_image must be a stored filename")
        return v

    @model_validator(mode="after")
    def _has_input(self) -> "PostRequest":
        if not self.website:
            # A link pasted into the topic or text means "write a post about this website".
            # A link in a script is read too; the script itself is kept exactly as written.
            link = find_url(self.topic, self.text, self.script)
            if link:
                self.website = link
                if self.topic and link in self.topic:
                    # "https://site.com write an overview" is an instruction, not a topic name: keep the
                    # words as notes for the writer and let the topic come from the website itself.
                    notes = self.topic.replace(link, " ").strip(" ,.-:")
                    self.topic = None
                    if notes and not self.script:
                        self.text = f"{self.text}\n\n{notes}" if self.text else notes
        if not any([self.topic, self.script, self.text, self.website, self.uploaded_image]):
            raise ValueError("Provide at least one of: topic, script, text, website or image")
        if self.script and self.text:
            raise ValueError("Provide either a script or text, not both")
        return self

    @property
    def input_type(self) -> InputType:
        written = self.script or self.text
        if self.script:
            return InputType.SCRIPT
        if self.website:
            return InputType.WEBSITE
        if written and self.uploaded_image:
            return InputType.TEXT_AND_IMAGE
        if written:
            return InputType.TEXT
        if self.uploaded_image and not self.topic:
            return InputType.IMAGE
        if self.uploaded_image and self.topic:
            return InputType.TEXT_AND_IMAGE
        return InputType.TOPIC
