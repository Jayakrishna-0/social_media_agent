"""Post Formatter Agent: platform formatting and validation; produces publish-ready payloads.

Formatting and validation are deterministic. The LLM is used only to condense text that
exceeds a platform limit, falling back to sentence-boundary truncation.
"""
from __future__ import annotations

from typing import Callable, Optional

from pydantic import BaseModel, Field

from app.agents.base import SocialAgent
from app.schemas.input_schema import ContentPreferences, Platform, channels_for
from app.schemas.post_schema import (
    CaptionSet,
    CondensedText,
    FacebookPayload,
    FormattedPayloads,
    ImageResult,
    ImageStatus,
    InstagramPayload,
    LinkedInPayload,
    SlackPayload,
    TwitterPayload,
    VideoResult,
    VideoStatus,
    WhatsAppPayload,
)
from app.tools.formatter_tools import (
    _URL_RE,
    FACEBOOK_MAX_HASHTAGS,
    INSTAGRAM_MAX_HASHTAGS,
    PLATFORM_RULES,
    TWITTER_MAX_HASHTAGS,
    compose,
    normalize_whitespace,
    strip_markdown,
    to_whatsapp_markup,
    truncate_at_sentence,
    truncate_weighted,
    twitter_length,
)
from app.utils.file_handler import UnsafePathError, resolve_media, media_key
from app.utils.logger import get_logger
from app.utils.media_handler import InvalidImageError, convert_for_platform

log = get_logger(__name__)


def image_post_text(body: str, tags: list[str], limit: int = 600, measure: Callable[[str], int] = len) -> str:
    """Text for the separate image post when a post's video and image go out as two posts. LinkedIn and X refuse
    the same text twice, so it is the post's opening idea, marked as the takeaway, not a copy of the post."""
    import re as _re

    first = _re.split(r"(?<=[.!?])\s+", " ".join((body or "").split()), maxsplit=2)
    short = " ".join(first[:2]) if len(first) > 1 and measure(" ".join(first[:2])) <= limit - 20 else first[0] if first else ""
    while short and measure("Key takeaway: " + short) > limit - 2:
        short = short[: max(0, len(short) - 20)].rsplit(" ", 1)[0] + "…"
    return compose("Key takeaway: " + short, tags) if tags else "Key takeaway: " + short


class FormatInput(BaseModel):
    captions: CaptionSet
    image: Optional[ImageResult] = None
    video: Optional[VideoResult] = None
    platforms: list[Platform]
    whatsapp_group_ids: list[str] = Field(default_factory=list)
    channel_ids: list[str] = Field(default_factory=list)  # Facebook Pages / Slack channels, "<platform>:<id>"
    preferences: ContentPreferences = Field(default_factory=ContentPreferences)


class PostFormatterAgent(SocialAgent):
    name = "Post Formatter Agent"
    role = "Formats and validates platform payloads"
    output_schema = CondensedText
    temperature = 0.0  # condensing must keep facts unchanged
    instructions = [
        "Shorten the given social media text to fit within the character limit while keeping its meaning, facts and tone.",
        "Return plain text only.",
    ]

    async def _fit(self, text: str, limit: int, measure: Callable[[str], int] = len) -> tuple[str, Optional[str]]:
        if measure(text) <= limit:
            return text, None
        if self.llm_available:
            try:
                condensed: CondensedText = await self.ask(
                    f"Character limit: {int(limit * 0.9)}\n\nText:\n{text}", schema=CondensedText
                )
                if 0 < measure(condensed.text) <= limit:
                    return normalize_whitespace(condensed.text), "Text condensed to fit the platform limit"
            except Exception as exc:
                log.warning("Condensing failed, truncating instead: %s", exc)
        if measure is twitter_length:
            return truncate_weighted(text, limit), "Text truncated to fit the platform limit"
        return truncate_at_sentence(text, limit), "Text truncated to fit the platform limit"

    def prepare_image(self, image: Optional[ImageResult], platform: Platform) -> tuple[Optional[str], Optional[str]]:
        """Return (project-relative path or None, warning)."""
        if image is None or image.status not in (ImageStatus.GENERATED, ImageStatus.UPLOADED_REUSED) or not image.path:
            return None, None
        rules = PLATFORM_RULES[platform]
        try:
            # the picture made in this platform's shape, else the main one
            path = resolve_media(image.variants.get(platform.value) or image.path, [self.settings.generated_images_dir, self.settings.upload_dir])
            converted = convert_for_platform(path, rules.max_image_bytes, set(rules.image_mimes))
        except (UnsafePathError, InvalidImageError, OSError) as exc:
            return None, f"{platform.value}: image dropped ({exc})"
        warning = f"{platform.value}: image re-encoded to meet format/size limits" if converted != path else None
        return media_key(converted), warning

    def _video_path(self, video: Optional[VideoResult]) -> Optional[str]:
        """The rendered MP4, if there is one and it is still inside generated_videos/."""
        if video is None or video.status != VideoStatus.GENERATED or not video.path:
            return None
        try:
            path = resolve_media(video.path, [self.settings.generated_videos_dir])
        except UnsafePathError:
            return None
        return media_key(path) if path.is_file() else None

    async def run(self, data: FormatInput) -> FormattedPayloads:
        result = FormattedPayloads(media_mix=data.preferences.media_mix)
        video_path = self._video_path(data.video)
        if data.video is not None and data.video.status == VideoStatus.GENERATED and video_path is None:
            result.warnings.append("The rendered video file is missing; posting without it")
        hashtags = data.captions.hashtags

        if Platform.LINKEDIN in data.platforms:
            rules = PLATFORM_RULES[Platform.LINKEDIN]
            body = normalize_whitespace(strip_markdown(data.captions.linkedin_caption))
            tags = " ".join(hashtags)
            body, note = await self._fit(body, rules.max_text_chars - (len(tags) + 2 if tags else 0))
            text = compose(body, hashtags)
            image_path, img_warning = self.prepare_image(data.image, Platform.LINKEDIN)
            for w in (note, img_warning):
                if w:
                    result.warnings.append(f"linkedin: {w}" if not w.startswith("linkedin") else w)
            if not body.strip():
                result.rejected[Platform.LINKEDIN.value] = "Empty LinkedIn text"
            elif img_warning and not image_path and not data.preferences.allow_post_without_image:
                result.rejected[Platform.LINKEDIN.value] = "Image required by preferences but invalid for LinkedIn"
            else:
                alt = data.image.alt_text if data.image else None
                result.linkedin = LinkedInPayload(text=text, image_path=image_path, image_alt_text=alt, video_path=video_path,
                                                  image_text=image_post_text(body, hashtags) if image_path and video_path else None)

        if Platform.WHATSAPP in data.platforms:
            rules = PLATFORM_RULES[Platform.WHATSAPP]
            image_path, img_warning = self.prepare_image(data.image, Platform.WHATSAPP)
            wa_tags = hashtags[:3]
            limit = rules.max_caption_chars if image_path else rules.max_text_chars
            tags = " ".join(wa_tags)
            body = normalize_whitespace(to_whatsapp_markup(data.captions.whatsapp_message))
            body, note = await self._fit(body, limit - (len(tags) + 2 if tags else 0))
            for w in (note, img_warning):
                if w:
                    result.warnings.append(f"whatsapp: {w}" if not w.startswith("whatsapp") else w)
            if not body.strip():
                result.rejected[Platform.WHATSAPP.value] = "Empty WhatsApp text"
            elif img_warning and not image_path and not data.preferences.allow_post_without_image:
                result.rejected[Platform.WHATSAPP.value] = "Image required by preferences but invalid for WhatsApp"
            else:
                result.whatsapp = WhatsAppPayload(
                    text=compose(body, wa_tags), image_path=image_path, video_path=video_path, group_ids=list(data.whatsapp_group_ids),
                    image_text=image_post_text(body, wa_tags) if image_path and video_path else None,
                )

        if Platform.INSTAGRAM in data.platforms:
            rules = PLATFORM_RULES[Platform.INSTAGRAM]
            image_path, img_warning = self.prepare_image(data.image, Platform.INSTAGRAM)
            ig_tags = hashtags[:INSTAGRAM_MAX_HASHTAGS]
            tags = " ".join(ig_tags)
            body = normalize_whitespace(strip_markdown(data.captions.instagram_caption or data.captions.linkedin_caption))
            body, note = await self._fit(body, rules.max_caption_chars - (len(tags) + 2 if tags else 0))
            for w in (note, img_warning):
                if w:
                    result.warnings.append(f"instagram: {w}" if not w.startswith("instagram") else w)
            if not image_path and not video_path and data.preferences.stage_images:
                result.warnings.append("instagram: needs an image or video before it can be posted; create one in the next step")
            if not image_path and not video_path and not data.preferences.stage_images:
                # Instagram has no text-only posts, so allow_post_without_image cannot apply here.
                result.rejected[Platform.INSTAGRAM.value] = "Instagram posts need an image or a video (neither was made or uploaded)"
            elif not body.strip():
                result.rejected[Platform.INSTAGRAM.value] = "Empty Instagram caption"
            else:
                result.instagram = InstagramPayload(text=compose(body, ig_tags), image_path=image_path, video_path=video_path,
                                                    image_text=image_post_text(body, ig_tags) if image_path and video_path else None)

        if Platform.TWITTER in data.platforms:
            limit = self.settings.twitter_max_chars
            image_path, img_warning = self.prepare_image(data.image, Platform.TWITTER)
            tw_tags = hashtags[:TWITTER_MAX_HASHTAGS]
            tags = " ".join(tw_tags)
            body = normalize_whitespace(strip_markdown(data.captions.twitter_text or data.captions.whatsapp_message))
            # keep a trailing website link intact: shorten only the text before it
            links = _URL_RE.findall(body)
            link = links[-1].rstrip(".,;:!?") if links and body.rstrip().endswith(links[-1]) else None
            if link:
                body = body[: body.rstrip().rfind(link)].rstrip()
            reserved = (twitter_length(tags) + 2 if tags else 0) + (twitter_length(link) + 2 if link else 0)
            body, note = await self._fit(body, limit - reserved, measure=twitter_length)
            if link:
                body = f"{body}\n\n{link}" if body else link
            for w in (note, img_warning):
                if w:
                    result.warnings.append(f"twitter: {w}" if not w.startswith("twitter") else w)
            if not body.strip():
                result.rejected[Platform.TWITTER.value] = "Empty tweet text"
            elif img_warning and not image_path and not data.preferences.allow_post_without_image:
                result.rejected[Platform.TWITTER.value] = "Image required by preferences but invalid for X"
            else:
                second = None
                if image_path and video_path:  # X refuses the same text twice: the image post says something shorter
                    short = image_post_text(body.split("\n\n" + link)[0] if link else body, [], limit - reserved, measure=twitter_length)
                    second = compose(f"{short}\n\n{link}" if link else short, tw_tags)
                result.twitter = TwitterPayload(text=compose(body, tw_tags), image_path=image_path, video_path=video_path, image_text=second)

        if Platform.FACEBOOK in data.platforms:
            # A Page post: the friendly photo-style caption (written for Instagram and Facebook), a few hashtags
            rules = PLATFORM_RULES[Platform.FACEBOOK]
            image_path, img_warning = self.prepare_image(data.image, Platform.FACEBOOK)
            fb_tags = hashtags[:FACEBOOK_MAX_HASHTAGS]
            tags = " ".join(fb_tags)
            body = normalize_whitespace(strip_markdown(data.captions.instagram_caption or data.captions.linkedin_caption))
            body, note = await self._fit(body, rules.max_text_chars - (len(tags) + 2 if tags else 0))
            for w in (note, img_warning):
                if w:
                    result.warnings.append(f"facebook: {w}" if not w.startswith("facebook") else w)
            if not body.strip():
                result.rejected[Platform.FACEBOOK.value] = "Empty Facebook text"
            elif img_warning and not image_path and not data.preferences.allow_post_without_image:
                result.rejected[Platform.FACEBOOK.value] = "Image required by preferences but invalid for Facebook"
            else:
                result.facebook = FacebookPayload(
                    text=compose(body, fb_tags), image_path=image_path, video_path=video_path,
                    channel_ids=channels_for(Platform.FACEBOOK, data.channel_ids),
                )

        if Platform.SLACK in data.platforms:
            # A team message: the short chat-style text, as plain text (Slack shows WhatsApp-style *bold* oddly)
            rules = PLATFORM_RULES[Platform.SLACK]
            image_path, img_warning = self.prepare_image(data.image, Platform.SLACK)
            body = normalize_whitespace(strip_markdown(data.captions.whatsapp_message or data.captions.linkedin_caption))
            body, note = await self._fit(body, rules.max_text_chars)
            for w in (note, img_warning):
                if w:
                    result.warnings.append(f"slack: {w}" if not w.startswith("slack") else w)
            if not body.strip():
                result.rejected[Platform.SLACK.value] = "Empty Slack message"
            elif img_warning and not image_path and not data.preferences.allow_post_without_image:
                result.rejected[Platform.SLACK.value] = "Image required by preferences but invalid for Slack"
            else:
                result.slack = SlackPayload(text=body, image_path=image_path, video_path=video_path,
                                            channel_ids=channels_for(Platform.SLACK, data.channel_ids))
        return result
