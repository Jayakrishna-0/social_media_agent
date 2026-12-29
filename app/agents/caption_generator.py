"""Caption Generator Agent: platform-specific captions and hashtags."""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from app.agents.base import SocialAgent
from app.schemas.input_schema import ContentPreferences, Platform
from app.schemas.post_schema import CaptionSet
from app.tools.caption_tools import limit_emojis, normalize_hashtags, strip_hashtags
from app.tools.content_tools import language_rule


class CaptionInput(BaseModel):
    original_topic: str
    angle: str
    content: str
    platforms: list[Platform]
    preferences: ContentPreferences = Field(default_factory=ContentPreferences)
    link: Optional[str] = None  # website the post is about; kept in every caption
    brand_voice: Optional[str] = None  # from the user's brand profile


class CaptionGeneratorAgent(SocialAgent):
    name = "Caption Generator Agent"
    role = "Adapts a post into LinkedIn, WhatsApp, Instagram and X captions with relevant hashtags"
    output_schema = CaptionSet
    temperature = 0.3  # adapt the verified post; never embellish it
    instructions = [
        "Adapt the given post for each platform without changing its facts.",
        "linkedin_caption: professional, scannable, short paragraphs, the full post (no hashtags inside).",
        "whatsapp_message: conversational and concise (under 120 words), suited to a group chat (no hashtags inside). "
        "It is also the Slack message, so keep it readable as plain text.",
        "instagram_caption: engaging, visual hook in the first line, short paragraphs, under 150 words (no hashtags inside). "
        "It is also the Facebook Page post. Only needed when instagram or facebook is a platform; otherwise leave it empty.",
        "twitter_text: one punchy tweet under 240 characters, no links or thread markers (no hashtags inside). "
        "Only needed when twitter is a platform; otherwise leave it empty.",
        "hashtags: specific and relevant to the topic and angle, no generic filler like #Motivation.",
        "description: one plain sentence (under 25 words) that describes the post and its picture; no hashtags, no emojis.",
        "Respect the requested emoji level; never use more than a couple of emojis unless asked.",
    ]

    async def run(self, data: CaptionInput) -> CaptionSet:
        prefs = data.preferences
        style = (
            "Style: PROMOTIONAL ad copy for every platform. Keep the hook, benefits, offer and call to action; make each "
            "version persuasive for that platform (LinkedIn: value for professionals; WhatsApp: short, punchy, friendly; "
            "Instagram: catchy first line and lively tone; X: one punchy line with the call to action). "
            "Never add offers, prices or deadlines that are not in the post.\n"
            if prefs.post_style == "promotional"
            else ""
        )
        prompt = (
            f"Original topic: {data.original_topic}\nAngle: {data.angle}\n{style}"
            f"Platforms: {', '.join(p.value for p in data.platforms)}\n"
            + (f"Write every caption in this brand voice: {data.brand_voice}\n" if data.brand_voice else "")
            + language_rule(prefs.language, "every caption and the description") + " "
            + f"Hashtags may be in {prefs.language} or English, whichever people searching the topic use.\n"
            + f"Tone: {prefs.tone}. Emoji level: {prefs.emoji_level}. "
            f"Hashtags: {'up to ' + str(prefs.max_hashtags) if prefs.include_hashtags else 'none'}.\n"
            + (f"Include this link exactly once in every caption: {data.link}\n" if data.link else "")
            + f"\nPost:\n{data.content}"
        )
        captions: CaptionSet = await self.ask(prompt)
        captions.linkedin_caption = limit_emojis(strip_hashtags(captions.linkedin_caption), prefs.emoji_level)
        captions.whatsapp_message = limit_emojis(strip_hashtags(captions.whatsapp_message), prefs.emoji_level)
        captions.instagram_caption = limit_emojis(strip_hashtags(captions.instagram_caption), prefs.emoji_level)
        captions.twitter_text = limit_emojis(strip_hashtags(captions.twitter_text), prefs.emoji_level)
        if not captions.linkedin_caption.strip():
            captions.linkedin_caption = data.content
        if not captions.whatsapp_message.strip():
            captions.whatsapp_message = data.content
        if {Platform.INSTAGRAM, Platform.FACEBOOK} & set(data.platforms) and not captions.instagram_caption.strip():
            captions.instagram_caption = captions.linkedin_caption
        if Platform.TWITTER in data.platforms and not captions.twitter_text.strip():
            captions.twitter_text = captions.whatsapp_message  # the formatter shortens it to fit
        captions.hashtags = normalize_hashtags(captions.hashtags, prefs.max_hashtags) if prefs.include_hashtags else []
        if data.link:  # the LLM may drop the link; make sure readers can reach the website
            for field in ("linkedin_caption", "whatsapp_message", "instagram_caption", "twitter_text"):
                text = getattr(captions, field)
                if text.strip() and data.link not in text:
                    setattr(captions, field, f"{text.rstrip()}\n\n{data.link}")
        return captions
