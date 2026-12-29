"""Platform-specific formatting rules and validation."""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.schemas.input_schema import Platform


@dataclass(frozen=True)
class PlatformRules:
    max_text_chars: int
    max_caption_chars: int  # when sent alongside media
    image_mimes: frozenset[str]
    max_image_bytes: int


PLATFORM_RULES = {
    # LinkedIn commentary limit: 3000 chars (Composio LINKEDIN_CREATE_LINKED_IN_POST docs).
    Platform.LINKEDIN: PlatformRules(3000, 3000, frozenset({"image/jpeg", "image/png"}), 8 * 1024 * 1024),
    # WhatsApp text: 4096 chars; media caption: 1024 chars; images: JPEG/PNG up to 5 MB.
    Platform.WHATSAPP: PlatformRules(4096, 1024, frozenset({"image/jpeg", "image/png"}), 5 * 1024 * 1024),
    # Instagram caption: 2200 chars, max 30 hashtags; image must be JPEG, max 8 MB (Composio schema).
    Platform.INSTAGRAM: PlatformRules(2200, 2200, frozenset({"image/jpeg"}), 8 * 1024 * 1024),
    # X: 280 weighted chars on basic accounts (TWITTER_MAX_CHARS); TWITTER_UPLOAD_MEDIA takes images under ~5 MB.
    Platform.TWITTER: PlatformRules(280, 280, frozenset({"image/jpeg", "image/png"}), 5 * 1024 * 1024),
    # Facebook Page posts allow ~63,000 characters; a Page post reads best far shorter, so keep a sane cap.
    # Photos: JPEG/PNG, well under Facebook's 10 MB limit.
    Platform.FACEBOOK: PlatformRules(5000, 5000, frozenset({"image/jpeg", "image/png"}), 8 * 1024 * 1024),
    # Slack: messages are cut off past 40,000 characters and Slack advises staying under 4,000.
    Platform.SLACK: PlatformRules(4000, 4000, frozenset({"image/jpeg", "image/png"}), 10 * 1024 * 1024),
}

FACEBOOK_MAX_HASHTAGS = 5

INSTAGRAM_MAX_HASHTAGS = 30
TWITTER_MAX_HASHTAGS = 2

_URL_RE = re.compile(r"https?://\S+")
# twitter-text v3 weighting: these ranges count 1, everything else (emoji, CJK...) counts 2.
_TWITTER_LIGHT_RANGES = ((0x0000, 0x10FF), (0x2000, 0x200D), (0x2010, 0x201F), (0x2032, 0x2037))
_TWITTER_URL_LENGTH = 23


def twitter_length(text: str) -> int:
    """Weighted tweet length as X counts it (URLs are always 23)."""
    urls = _URL_RE.findall(text)
    rest = _URL_RE.sub("", text)
    weight = sum(1 if any(lo <= ord(ch) <= hi for lo, hi in _TWITTER_LIGHT_RANGES) else 2 for ch in rest)
    return weight + _TWITTER_URL_LENGTH * len(urls)


def truncate_weighted(text: str, limit: int) -> str:
    """Truncate at a sentence boundary until the weighted tweet length fits."""
    while twitter_length(text) > limit and text:
        overflow = twitter_length(text) - limit
        text = truncate_at_sentence(text, max(1, len(text) - overflow))
    return text


def strip_markdown(text: str) -> str:
    """Remove markdown that LinkedIn renders literally."""
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", text)
    text = re.sub(r"(\*\*|__)(.+?)\1", r"\2", text)
    text = re.sub(r"(?<!\w)[*_](\S[^*_]*?)[*_](?!\w)", r"\1", text)
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.M)
    text = re.sub(r"^\s*[-*+]\s+", "• ", text, flags=re.M)
    return text


def to_whatsapp_markup(text: str) -> str:
    """Convert markdown emphasis to WhatsApp markup (*bold*, _italic_)."""
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1: \2", text)
    text = re.sub(r"(\*\*|__)(.+?)\1", r"*\2*", text)
    text = re.sub(r"^#{1,6}\s*(.+)$", r"*\1*", text, flags=re.M)
    text = re.sub(r"^\s*[-+]\s+", "• ", text, flags=re.M)
    return text


def normalize_whitespace(text: str) -> str:
    text = text.replace("\r\n", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def compose(body: str, hashtags: list[str]) -> str:
    return f"{body}\n\n{' '.join(hashtags)}" if hashtags else body


def truncate_at_sentence(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    boundary = max(cut.rfind(". "), cut.rfind("\n"), cut.rfind("! "), cut.rfind("? "))
    if boundary > limit * 0.6:
        return cut[: boundary + 1].rstrip()
    return cut.rstrip() + "…"
