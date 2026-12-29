"""Image Generator Agent: reuses uploaded images or generates a fresh one.

Rules: an uploaded image is never silently replaced; a failure is never reported as generated.
"""
from __future__ import annotations

import asyncio
import dataclasses
import difflib
import io
import random
import re
import uuid
from typing import Literal, Optional

from pydantic import BaseModel

from app.agents.base import SocialAgent, coerce_output
from app.schemas.input_schema import ImageMode
from app.schemas.post_schema import ImagePrompt, ImageResult, ImageStatus, ImageTextRead
from app.utils.token_usage import record_usage
from app.schemas.idea_schema import CarouselPlan, CreativeDirection
from app.tools.image_providers import ImageProviderRegistry
from app.tools.image_tools import ImageEditUnsupported, ImageProvider, store_generated_image
from app.utils.image_models import ImageChoiceError
from app.tools.website_tools import fetch_logo
from app.utils.file_handler import UnsafePathError, media_key, resolve_media
from app.utils.logger import get_logger
from app.utils.aspects import base_size, native_size
from app.utils.media_handler import (
    CORNERS, InvalidImageError, add_logo, cover_to_size, ensure_size, fit_to_size, inspect_image_bytes,
)
from app.utils.retry_handler import PermanentError, retry_async

log = get_logger(__name__)


class ImageInput(BaseModel):
    original_topic: str
    angle: str
    content: str
    image_mode: ImageMode = ImageMode.AUTO
    image_style: Literal["poster", "illustration", "infographic", "carousel"] = "poster"
    direction: Optional[str] = None  # the user's own creative direction: followed first
    headline: Optional[str] = None  # the post's hook, fallback poster headline
    uploaded_image: Optional[str] = None  # stored filename inside the uploads directory
    promotional: bool = False  # design an ad creative instead of an informative poster
    offer: Optional[str] = None  # the user's real offer, shown on a badge exactly as written
    brand_name: Optional[str] = None  # context for the concept only; never rendered in the image
    brand_color: Optional[str] = None  # validated hex colour from the website
    logo_urls: list[str] = []  # the website's real logo candidates; composited onto poster/ad images
    user_request: Optional[str] = None  # the user's own words: what they asked for comes first
    sizes: dict[str, str] = {}  # platform -> "WIDTHxHEIGHT": one image is made per distinct shape



# ===========================================================================================
# IMAGE INSTRUCTIONS: the creative direction for designed images (image_style "poster" / "Ad creative").
#   PLANNER_RULES: what the text model is told when it plans the image (concept, scene, wording).
#   DESIGN_RULES:  added to the final prompt sent to the image model (look, typography, limits).
# No reference layouts: the planner is prompted with a structured brief (context, specifics, tone,
# limitations, several versions -> pick the best), so each image is designed for its own post.
# Illustrations ("illustration" style) don't use these rules and never contain text.
# ===========================================================================================
PLANNER_RULES: list[str] = [
    # Context
    "Context: you are a senior art director at a top creative agency. You are designing the single image for a "
    "promotional social media post about the product below. Read the post carefully: who the product is for, the "
    "problem it solves and the main benefit it promises.",
    # Multiple versions, then choose
    "Versions: first think of THREE clearly different creative concepts for this post, for example (1) a bold visual "
    "metaphor for the benefit, (2) the product or its result in a real, relatable moment, and (3) a striking graphic "
    "or typographic idea. Then choose the one that is most surprising and memorable while still selling the benefit "
    "at a glance. Describe only the chosen concept.",
    # Specifics: what and how
    "Specifics: in 'prompt', describe the chosen image precisely: the main subject and what it is doing, supporting "
    "objects, the setting, the composition and where the text sits, camera angle, lighting, colour palette, "
    "materials and rendering style (photo, 3D render, illustration). For apps, software and websites, show the "
    "product on a device whose screen is built only from visuals (cards, icons, charts, photos, no words).",
    # Tone of voice
    "Tone: match the image to the post's tone: energetic and bold for launches and offers, warm and human for "
    "services about people, sleek and confident for business software, playful for consumer products.",
    # Limitations
    "Limitations: avoid clichés (robots, glowing brains, handshakes, light bulbs, people pointing at screens, generic "
    "stock offices) and avoid template looks. Never add names, prices, dates or numbers the post does not state.",
    # Text on the image
    "'headline' = a bold, clever promise of 3 to 5 words that sells the result; it must be true to the post. "
    "'subheadline' = one supporting line of at most 10 words. 'call_to_action' = 2 or 3 words.",
    "'key_points' = 3 or 4 features from the post, each written as 'Title: description', where the title has 2 or "
    "3 words and the description is one short line of 4 to 7 plain, common words (for example 'Instant answers: "
    "find any document in seconds'). Use only facts the post states.",
    "'concept' = the chosen concept in one sentence.",
]
DESIGN_RULES: list[str] = [
    "Quality: a premium, scroll-stopping promotional image for social media, with one striking focal point, a clear "
    "visual hierarchy, generous margins and polished, high-end rendering (realistic lighting, depth, materials and "
    "detail). Never flat clip art, simple outline icons or an empty background.",
    "Colour: the brand colour given below as the main colour; without one, the palette in the description.",
    "Typography: the Headline is large, bold, modern and perfectly legible, with its key word emphasised in the main "
    "colour; any other text is smaller and clearly secondary. Text sits on calm areas of the image.",
    "Features: each Feature title is bold, with its Feature description in a smaller, regular weight directly "
    "under it, next to a glossy icon that matches it. Arrange the features as a neat, evenly spaced list or grid "
    "with clear spacing, so every line is easy to read.",
    "Device screens, if any, are sharp and show a clean interface made ONLY of visuals: app icons, photos, charts, "
    "avatars, coloured cards and buttons. Screens contain NO letters, words or numbers at all.",
    "No website address, footer bar, copyright symbol, signature or watermark anywhere; the corners stay clean.",
    "Never draw the advertised brand's own logo or name: the real logo is added afterwards. Icons of well-known tools "
    "named in the description may appear.",
    "No placeholder text, invented names, prices or statistics: every word in the image is one of the texts listed "
    "below, in large, clear, perfectly spelled letters.",
]

# Infographic ("infographic" style): an information graphic with a clear structure and readable text.
INFOGRAPHIC_RULES: list[str] = [
    "Context: you are a senior information designer. Design the single image for a social media post as an INFOGRAPHIC "
    "that explains the post's key information at a glance. Read the post: what must the reader learn?",
    "Structure: a title at the top, then 3 to 5 clearly separated sections (numbered steps, a vertical flow or a neat "
    "grid), each with one simple icon, a short bold label and one short line. Describe this layout precisely in "
    "'prompt': where the title sits, how the sections are arranged and connected, the colour palette (one main colour "
    "plus one accent), the icon style and the background. No photos of people, no clutter.",
    "Readability: little text, large letters, strong contrast, generous spacing, everything aligned on a grid.",
    "'headline' = the infographic title, 3 to 6 words, true to the post. 'subheadline' = one supporting line of at "
    "most 10 words. 'key_points' = 3 to 5 sections, each written as 'Label: line', the label 1 to 3 words and the line "
    "4 to 8 plain words. 'call_to_action' = 2 or 3 words (may be empty). 'concept' = the idea in one sentence.",
]
INFOGRAPHIC_DESIGN: list[str] = [
    "Quality: a clean, professional infographic with a clear visual hierarchy: title first, then the sections in "
    "reading order. Flat, modern vector style with consistent icons and perfectly aligned elements.",
    "Colour: the brand colour below as the main colour with one accent; without a brand colour, the palette in the "
    "description. High contrast between text and background.",
    "Typography: the title is large and bold; each section has a bold label with its line under it in a smaller regular "
    "weight. Letters are large, sharp and perfectly legible; nothing is cramped or overlapping.",
    "No website address, footer bar, copyright symbol, signature or watermark anywhere; the corners stay clean.",
    "Never draw the advertised brand's own logo or name: the real logo is added afterwards.",
    "No placeholder text, invented names, prices or statistics: every word in the image is one of the texts listed "
    "below, in large, clear, perfectly spelled letters.",
]
CAROUSEL_DESIGN: list[str] = [
    "Consistency: this slide belongs to one carousel. Use EXACTLY the shared design system given (palette, background, "
    "typography, icon style, margins) so all slides look like one family.",
    "Typography: the headline is large, bold and perfectly legible on a calm area; the supporting line is smaller. "
    "Generous margins, one clear focal point, polished modern rendering.",
    "No website address, footer bar, copyright symbol, signature, watermark or slide counter anywhere.",
    "Never draw the advertised brand's own logo or name: the real logo is added afterwards.",
    "No invented names, prices or statistics: every word in the image is one of the texts listed below, spelled exactly.",
]

# What the planner must return. This is the data contract, not creative direction.
POSTER_OUTPUT = (
    "Return: 'prompt' = a description of the image to generate; 'headline', 'subheadline', 'key_points' and "
    "'call_to_action' = the short texts to show on the image, taken from the post (leave any of them empty when "
    "not needed); 'concept' = the image idea in one sentence; and a short 'alt_text'."
)
ILLUSTRATION_OUTPUT = "Return: 'prompt' = a description of the image to generate (no text in it) and a short 'alt_text'."
# Accuracy rules (zero tolerance for invented or misspelled content), kept independent of the creative direction.
FACT_RULES = [
    "Only use facts that are in the post. Never invent offers, prices, numbers, features, contact details or URLs.",
    "Never put the brand or product name in any image text: the real logo is added afterwards.",
]
MAX_BADGE_WORDS = 8
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def _short(text: str, words: int) -> str:
    return " ".join(text.replace('"', "'").split()[:words])


def drop_brand_mentions(design: ImagePrompt, brand_name: Optional[str]) -> None:
    """Remove short image texts that name the brand: the model misspells names and the logo already shows it."""
    words = [w.lower() for w in (brand_name or "").replace("-", " ").split() if len(w) >= 3]
    if not words:
        return
    mentions = lambda text: any(w in text.lower() for w in words)  # noqa: E731
    if mentions(design.call_to_action):
        design.call_to_action = ""
    if mentions(design.subheadline):
        design.subheadline = ""
    design.key_points = [p for p in design.key_points if not mentions(p)]


def grounded(text: str, source: str) -> bool:
    """Zero tolerance for invented numbers: every number in an image text must appear in the post."""
    return all(number in source for number in _NUMBER.findall(text))


def ground_texts(design: ImagePrompt, source: str, fallback_headline: Optional[str]) -> None:
    """Drop image texts whose numbers are not in the post (e.g. 'Integrates 45+ tools' when 45 is unstated)."""
    design.key_points = [p for p in design.key_points if grounded(p, source)]
    if not grounded(design.subheadline, source):
        design.subheadline = ""
    if not grounded(design.headline, source):
        design.headline = fallback_headline if fallback_headline and grounded(fallback_headline, source) else ""
    if not grounded(design.call_to_action, source):
        design.call_to_action = ""


def canvas_rule(size: str) -> str:
    """Composition guidance for the configured IMAGE_SIZE (e.g. '1088x1360' -> a tall 4:5 portrait)."""
    try:
        width, height = (int(v) for v in size.lower().split("x"))
    except ValueError:
        return ""
    if height > width * 1.05:
        return (
            "Canvas: a tall portrait canvas (about 4:5). Use the full height: headline area at the top, the hero "
            "visual in the middle, features and the call to action in the lower part, with nothing important at "
            "the very edges."
        )
    if width > height * 1.05:
        return "Canvas: a wide landscape canvas. Spread the composition horizontally, with text on one side."
    return "Canvas: a square canvas. Balance the composition within the square."


def logo_space(corner: str) -> str:
    return f"Leave the {corner} corner free of text and important details: a logo is placed there afterwards."


def split_feature(point: str) -> tuple[str, str]:
    """'Instant answers: find any document in seconds' -> ('Instant answers', 'find any document in seconds')."""
    for sep in (":", " — ", " – ", " - "):
        if sep in point:
            title, detail = point.split(sep, 1)
            title, detail = title.strip(), detail.strip()
            if title and detail:
                return title, detail[0].upper() + detail[1:]
    return point.strip(), ""


def image_texts(design: ImagePrompt, headline: Optional[str], offer: Optional[str], max_points: int = 4) -> list[tuple[str, str]]:
    """The exact (label, text) pairs the image shows; the spelling check expects the same list."""
    texts = [("Headline", _short(design.headline or headline or "", 8)), ("Subheadline", _short(design.subheadline, 12))]
    for point in [p for p in design.key_points if p.strip()][:max_points]:
        title, detail = split_feature(point)
        texts.append(("Feature title", _short(title, 4)))
        if detail:
            texts.append(("Feature description", _short(detail, 8)))
    if offer and len(offer.split()) <= MAX_BADGE_WORDS:
        texts.append(("Offer", _short(offer, MAX_BADGE_WORDS)))
    cta = design.call_to_action.strip()
    if cta and len(cta.split()) <= 4:  # a cut-off call to action reads worse than none
        texts.append(("Call to action", _short(cta, 4)))
    return [(label, text) for label, text in texts if text.strip()]


def final_image_prompt(
    design: ImagePrompt,
    texts: list[tuple[str, str]],
    *,
    with_text: bool,
    brand_color: Optional[str] = None,
    logo_corner: Optional[str] = None,
    canvas: str = "",
    rules: Optional[list[str]] = None,
) -> str:
    """The prompt sent to the image model: the planned image, the design rules and the exact text."""
    lines = [design.prompt.strip(), *((rules or DESIGN_RULES) if with_text else [])]
    if canvas:
        lines.append(canvas)
    if brand_color:
        lines.append(f"Brand colour: {brand_color}.")
    if logo_corner:
        lines.append(logo_space(logo_corner))
    if with_text and texts:
        lines.append("Show ONLY the text below, spelled exactly as written, and no other words or letters:")
        lines += [f'- {label}: "{text}"' for label, text in texts]
    else:
        lines.append("The image contains no text, letters, logos or watermarks.")
    return "\n".join(lines)


_WORD = re.compile(r"[A-Za-z][A-Za-z'’-]{2,}")
READ_TEXT_PROMPT = (
    "Transcribe every word that is visible in this image exactly as it is drawn, letter by letter, including any "
    "spelling mistakes. Do not correct, translate or guess. Return the words in reading order."
)


def _forms(word: str) -> set[str]:
    """The ways one approved word may correctly appear when read back: any apostrophe, without a possessive "'s",
    singular or plural, and each part of a hyphenated word on its own ('AI-powered' may be read as 'AI powered')."""
    w = word.lower().replace("’", "'").replace("‘", "'").strip("'-")
    out = {w, w.replace("-", ""), w.replace("'", "")}
    if w.endswith("'s"):
        out.add(w[:-2])
    for part in re.split(r"[-']", w):
        if len(part) >= 2:
            out.add(part)
    for f in list(out):
        out |= {f + "s", f + "es"}
        if f.endswith("es") and len(f) > 4:
            out.add(f[:-2])
        if f.endswith("s") and len(f) > 3:
            out.add(f[:-1])
    return {f for f in out if f}


def _vocab(expected: list[str]) -> tuple[set[str], set[str]]:
    """(every accepted form of the approved words, the approved words themselves for near-miss matching)."""
    accepted: set[str] = set()
    base: set[str] = set()
    for text in expected:
        for w in _WORD.findall(text.replace("’", "'")):
            accepted |= _forms(w)
            base.add(w.lower())
    return accepted, base


def _read_tokens(read_words: list[str]) -> list[str]:
    return [w for chunk in read_words for w in _WORD.findall(chunk.replace("’", "'"))]


def spelling_errors(read_words: list[str], expected: list[str]) -> list[tuple[str, str]]:
    """Words on the image that are near-misses of an approved word: ('knewledge', 'knowledge').

    Unrelated words (a logo, decorative lettering) are ignored; only garbled approved words count. A correct word
    read back a little differently (curly apostrophe, a hyphenated word split in two, singular/plural) is not an
    error: each false alarm would cost a whole redraw.
    """
    accepted, base = _vocab(expected)
    errors: list[tuple[str, str]] = []
    for word in _read_tokens(read_words):
        if _forms(word) & accepted:
            continue
        close = difflib.get_close_matches(word.lower(), base, n=1, cutoff=0.75)
        if close and (word, close[0]) not in errors:
            errors.append((word, close[0]))
    return errors


# A single stray word can be an icon label the reader guessed; two or more means real unwanted text.
MIN_EXTRA_WORDS = 2


def extra_words(read_words: list[str], expected: list[str]) -> list[str]:
    """Words on the image that are neither approved nor a misspelling of an approved word
    (gibberish on device screens, fake watermarks, invented labels)."""
    accepted, base = _vocab(expected)
    extras: list[str] = []
    for word in _read_tokens(read_words):
        if _forms(word) & accepted or difflib.get_close_matches(word.lower(), base, n=1, cutoff=0.75) or word in extras:
            continue
        extras.append(word)
    return extras


class ImageGeneratorAgent(SocialAgent):
    name = "Image Generator Agent"
    role = "Plans and generates post images, or reuses an uploaded one"
    output_schema = ImagePrompt
    temperature = 1.0  # more varied creative ideas (text planner only; no extra image cost)
    instructions = [
        "Plan the image for a social media post.",
        "The user's request comes first: if it says what the image should show, plan exactly that.",
    ]

    def __init__(self, *args, provider: Optional[ImageProvider] = None, providers: Optional[ImageProviderRegistry] = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.provider = provider  # the default image model (what a post gets when it chose none)
        self.providers = providers or ImageProviderRegistry(self.settings, default=provider)

    def provider_for(self, selection: Optional[tuple[Optional[str], Optional[str]]] = None) -> Optional[ImageProvider]:
        """The image model a post chose ((provider, model); (None, None) = the default).

        Raises ImageChoiceError when the choice is unknown or the server has no key for it; the choice is never swapped silently.
        """
        provider, model = selection or (None, None)
        return self.providers.resolve(provider, model)

    def _reuse_upload(self, filename: str, sizes: Optional[dict[str, str]] = None) -> ImageResult:
        try:
            path = resolve_media(f"uploads/{filename}", [self.settings.upload_dir])
            data = path.read_bytes()
            info = inspect_image_bytes(data, self.settings.max_upload_bytes)
        except (UnsafePathError, OSError, InvalidImageError) as exc:
            return ImageResult(status=ImageStatus.FAILED, error=f"Uploaded image unavailable: {exc}")
        return ImageResult(
            variants=self._crop_variants(data, sizes or {}),
            status=ImageStatus.UPLOADED_REUSED,
            path=media_key(path),
            mime_type=info.mime_type,
            width=info.width,
            height=info.height,
            size_bytes=info.size_bytes,
        )

    def _crop_variants(self, data: bytes, sizes: dict[str, str]) -> dict[str, str]:
        """The uploaded picture cropped to each platform's shape: {platform: path}. A failed crop is skipped."""
        variants: dict[str, str] = {}
        done: dict[str, str] = {}
        for platform, size in sizes.items():
            try:
                if size not in done:
                    width, height = (int(v) for v in size.lower().split("x"))
                    path, _ = store_generated_image(cover_to_size(data, width, height), self.settings.generated_images_dir)
                    done[size] = media_key(path)
                variants[platform] = done[size]
            except Exception as exc:  # the original is used for this platform
                log.warning("Could not crop the uploaded image to %s: %s", size, exc)
        return variants

    async def run(self, data: ImageInput, selection: Optional[tuple[Optional[str], Optional[str]]] = None) -> ImageResult:
        mode = data.image_mode
        if mode == ImageMode.NONE:
            return ImageResult(status=ImageStatus.SKIPPED, error="Image disabled by preferences")
        if data.uploaded_image and mode in (ImageMode.AUTO, ImageMode.REUSE_UPLOADED):
            return self._reuse_upload(data.uploaded_image, data.sizes)
        if mode == ImageMode.REUSE_UPLOADED:
            return ImageResult(status=ImageStatus.SKIPPED, error="No uploaded image to reuse")
        try:
            provider = self.provider_for(selection)
        except ImageChoiceError as exc:  # the post asked for a model this server cannot use: say so, do not switch
            return ImageResult(status=ImageStatus.FAILED, error=str(exc))
        if provider is None:
            status = ImageStatus.FAILED if mode == ImageMode.GENERATE else ImageStatus.SKIPPED
            return ImageResult(status=status, error="No image generation provider configured")

        try:
            if data.image_style == "carousel":
                return await self._run_carousel(data, provider)
            infographic = data.image_style == "infographic"
            poster = data.image_style in ("poster", "infographic")  # designed images: they carry the approved text
            offer_text = data.offer if data.image_style == "poster" and data.promotional else None
            rules = [*(INFOGRAPHIC_RULES if infographic else PLANNER_RULES if poster else []),
                     POSTER_OUTPUT if poster else ILLUSTRATION_OUTPUT, *FACT_RULES]
            context = [
                f"Creative direction from the user (follow it; it replaces your own concept choices, but never add facts the post does not state): {data.direction.strip()[:1200]}"
                if data.direction and data.direction.strip() else "",
                f"Original topic: {data.original_topic}",
                f"Angle: {data.angle}",
                f"The user's request (follow it first): {data.user_request[:1000]}" if data.user_request else "",
                f"Product/brand (context only, do not show it): {data.brand_name}" if data.brand_name else "",
                f"Offer (use exactly, never invent others): {offer_text}" if offer_text else "",
            ]
            prompt: ImagePrompt = await self.ask(
                "Rules:\n" + "\n".join(rules) + "\n\n" + "\n".join(c for c in context if c)
                + f"\nPost:\n{data.content[:1500]}"
            )
            drop_brand_mentions(prompt, data.brand_name)
            ground_texts(prompt, f"{data.content}\n{data.offer or ''}", data.headline)
            texts = image_texts(prompt, data.headline, offer_text, 5 if infographic else 4) if poster else []
            # The real logo is fetched first so the image model only reserves space when there is one to place.
            logo = await fetch_logo(data.logo_urls) if poster and data.logo_urls else None
            # The logo goes to a random corner; add_logo moves it if that corner turns out busy.
            corner = random.choice(CORNERS) if logo is not None else None
            rendered = await self._render_all(data, prompt, texts, logo, corner, poster, provider)
        except Exception as exc:
            log.warning("Image generation failed: %s", exc)
            return ImageResult(status=ImageStatus.FAILED, error=f"Image generation failed: {exc}")
        primary = rendered[next(iter(rendered))]
        path, info, final_prompt, warnings = primary
        variants = {
            platform: media_key(rendered[size][0])
            for platform, size in data.sizes.items()
            if size in rendered
        }
        return ImageResult(
            status=ImageStatus.GENERATED,
            provider=provider.name,
            model=provider.model or None,
            path=media_key(path),
            mime_type=info.mime_type,
            width=info.width,
            height=info.height,
            size_bytes=info.size_bytes,
            prompt=final_prompt,
            alt_text=prompt.alt_text,
            concept=prompt.concept or None,
            warnings=warnings,
            variants=variants,
        )

    async def _render_all(self, data: ImageInput, prompt: ImagePrompt, texts, logo, corner, poster: bool, provider: ImageProvider) -> dict:
        """ONE drawn picture for the post, fitted to every other channel shape: {size: (path, info, final_prompt, warnings)}.

        The square is drawn when any channel uses it (the default for all of them), otherwise the first channel's shape.
        Other shapes get the whole picture centred on a blurred fill (fit_to_size), so no text is ever cropped and only
        one image call (plus its spelling check) is spent however many channels the post has. The main size comes first.
        """
        sizes = list(dict.fromkeys(data.sizes.values())) or [self.settings.image_size]
        main = base_size(sizes)
        path, info, final_prompt, warnings = await self._render(prompt, texts, logo, corner, poster, data, main, provider)
        rendered: dict = {main: (path, info, final_prompt, warnings)}
        others = [s for s in sizes if s != main]
        if others:
            raw = path.read_bytes()
            for size in others:
                rendered[size] = (*self._fit_copy(raw, size, main, path, info), final_prompt, warnings)
        return rendered

    def _fit_copy(self, raw: bytes, size: str, main: str, path, info):
        """The main picture fitted whole to another shape and stored; the main picture itself when fitting fails."""
        try:
            width, height = (int(v) for v in size.lower().split("x"))
            return store_generated_image(fit_to_size(raw, width, height), self.settings.generated_images_dir)
        except Exception as exc:  # that channel then uses the main picture as it is
            log.warning("Could not fit the %s picture to %s: %s", main, size, exc)
            return path, info

    async def _render(self, prompt: ImagePrompt, texts, logo, corner, poster: bool, data: ImageInput, size: str, provider: ImageProvider):
        final_prompt = final_image_prompt(
            prompt,
            texts,
            with_text=poster,
            brand_color=data.brand_color if poster else None,
            logo_corner=corner,
            canvas=canvas_rule(size),
            rules=INFOGRAPHIC_DESIGN if data.image_style == "infographic" else None,
        )
        width, height = (int(v) for v in size.lower().split("x"))
        asked = native_size(width, height)  # models take multiples of 16; the result is resized to exactly `size`
        raw = await retry_async(lambda: provider.generate_image(final_prompt, asked), self.policy, label="image generation")
        warnings: list[str] = []
        if texts and self.settings.image_text_check and self.llm_available:
            raw, warnings = await self._check_spelling(raw, final_prompt, [t for _, t in texts], asked, provider)
        raw = ensure_size(raw, width, height)
        if logo is not None:
            try:
                raw = add_logo(raw, logo, preferred=corner)
            except Exception as exc:  # the image is still usable without the logo
                log.warning("Could not place the logo on the image: %s", exc)
        path, info = store_generated_image(raw, self.settings.generated_images_dir)
        return path, info, final_prompt, warnings

    async def _run_carousel(self, data: ImageInput, provider: ImageProvider) -> ImageResult:
        """3 to 5 slides that share one design system. One planning call, then one image per slide (all at once)."""
        size = next(iter(data.sizes.values()), self.settings.image_size)  # the first channel's shape
        source = f"{data.content}\n{data.offer or ''}"
        prompt = (
            "Plan a social media CAROUSEL (swipeable slides) for this post. First define ONE design system shared by "
            "every slide (palette with a main and an accent colour, background style, typography, icon style) in 'style'. "
            "Then write 3 to 5 slides: slide 1 is a scroll-stopping hook, the middle slides each make one point from the "
            "post, the last is a call to action. Each slide has a headline (at most 6 words) and an optional supporting line "
            "(at most 14 words). Use only facts the post states; never invent numbers, prices or offers; never name the brand.\n"
            + (f"Creative direction from the user (follow it): {data.direction.strip()[:1200]}\n" if data.direction and data.direction.strip() else "")
            + (f"The user's request (follow it first): {data.user_request[:800]}\n" if data.user_request else "")
            + f"Topic: {data.original_topic}\nAngle: {data.angle}\nPost:\n{data.content[:1800]}"
        )
        plan: CarouselPlan = await self.ask(prompt, schema=CarouselPlan)
        slides = []
        for slide in plan.slides[:5]:
            headline = _short(slide.headline, 8)
            if not headline or not grounded(headline, source):
                continue
            body = _short(slide.body, 16)
            slides.append((headline, body if grounded(body, source) else ""))
        if len(slides) < 2:
            raise PermanentError("The AI could not plan a carousel from this post. Try again or change the creative direction.")
        logo = await fetch_logo(data.logo_urls) if data.logo_urls else None
        corner = random.choice(CORNERS) if logo is not None else None
        width, height = (int(v) for v in size.lower().split("x"))
        asked = native_size(width, height)

        async def one(index: int, headline: str, body: str):
            role = "the cover slide: a bold hook" if index == 0 else "the final slide: a clear call to action" if index == len(slides) - 1 else "a content slide: one point"
            texts = [("Headline", headline), *([("Supporting line", body)] if body else [])]
            lines = [
                f"Slide {index + 1} of {len(slides)} of ONE social media carousel; this is {role}.",
                f"Shared design system for ALL slides: {plan.style.strip()}",
                *CAROUSEL_DESIGN, canvas_rule(size),
                *([f"Brand colour: {data.brand_color}."] if data.brand_color else []),
                *([logo_space(corner)] if corner else []),
                "Show ONLY the text below, spelled exactly as written, and no other words or letters:",
                *[f'- {label}: "{text}"' for label, text in texts],
            ]
            final = "\n".join(lines)
            raw = await retry_async(lambda: provider.generate_image(final, asked), self.policy, label="image generation")
            warnings: list[str] = []
            if self.settings.image_text_check and self.llm_available:
                raw, warnings = await self._check_spelling(raw, final, [t for _, t in texts], asked, provider)
            raw = ensure_size(raw, width, height)
            if logo is not None:
                try:
                    raw = add_logo(raw, logo, preferred=corner)
                except Exception as exc:
                    log.warning("Could not place the logo on slide %s: %s", index + 1, exc)
            path, info = store_generated_image(raw, self.settings.generated_images_dir)
            return path, info, raw, warnings

        results = await asyncio.gather(*(one(i, h, b) for i, (h, b) in enumerate(slides)), return_exceptions=True)
        if isinstance(results[0], BaseException):
            raise results[0]
        done = [r for r in results if not isinstance(r, BaseException)]
        warnings = [w for r in done for w in r[3]]
        if len(done) < len(results):
            warnings.append(f"{len(results) - len(done)} carousel slide(s) could not be made and were left out.")
        if len(set(data.sizes.values())) > 1:
            warnings.append(f"Carousel slides are {width}×{height}; channels with another shape show the cover cropped to their shape.")
        cover_path, cover_info, cover_raw, _ = done[0]
        return ImageResult(
            status=ImageStatus.GENERATED, provider=provider.name, model=provider.model or None,
            path=media_key(cover_path), mime_type=cover_info.mime_type, width=cover_info.width, height=cover_info.height,
            size_bytes=cover_info.size_bytes, prompt=plan.style, alt_text=plan.alt_text or None,
            concept=f"Carousel: {slides[0][0]}", warnings=warnings,
            slides=[media_key(r[0]) for r in done],
            variants=self._crop_variants(cover_raw, data.sizes),
        )

    async def suggest_direction(
        self, creative_type: str, topic: str, headline: Optional[str], content: str, description: Optional[str] = None,
        brand_name: Optional[str] = None, platforms: tuple[str, ...] = (),
    ) -> str:
        """An editable visual direction written from the approved text, before any image is made."""
        kind = {
            "ad": "an AD CREATIVE: a bold promotional visual with a headline, key benefits and a call to action",
            "illustration": "an ILLUSTRATION: a picture without any text",
            "infographic": "an INFOGRAPHIC: a structured information graphic with a title and 3 to 5 labelled sections",
            "carousel": "a CAROUSEL: 3 to 5 swipeable slides that share one design system (hook, points, call to action)",
        }.get(creative_type, "a social media image")
        prompt = (
            f"Write the visual direction for {kind}. Base it on the approved post below. In 2 to 4 sentences describe the "
            "mood, colours (name a main colour), the main subject or layout, how text and the call to action are placed, and "
            "the style. Do not add facts, prices or offers the post does not state, and never describe the brand's logo.\n"
            f"Topic: {topic}\nHeadline: {headline or '(none)'}\n"
            + (f"Description: {description}\n" if description else "")
            + (f"Channels: {', '.join(platforms)}\n" if platforms else "")
            + f"Post:\n{content[:1800]}"
        )
        direction: CreativeDirection = await self.ask(prompt, schema=CreativeDirection)
        return " ".join(direction.direction.split())[:900]

    async def edit_carousel(
        self, slides: list[str], instruction: str, sizes: dict[str, str],
        selection: Optional[tuple[Optional[str], Optional[str]]] = None,
    ) -> ImageResult:
        """The same change on every slide (each at its own size), so the carousel stays one family."""
        from PIL import Image as PILImage

        base = [self.settings.generated_images_dir, self.settings.upload_dir]
        with PILImage.open(resolve_media(slides[0], base)) as first:
            size = f"{first.width}x{first.height}"
        parts = await asyncio.gather(*(self.edit({size: p}, instruction, {"slide": size}, selection) for p in slides))
        failed = next((r for r in parts if r.status != ImageStatus.GENERATED), None)
        if failed is not None:
            return failed  # nothing is replaced when one slide could not be edited
        cover = resolve_media(parts[0].path, base).read_bytes()
        return parts[0].model_copy(update={
            "slides": [r.path for r in parts], "variants": self._crop_variants(cover, sizes),
            "concept": f"Edited carousel: {instruction.strip()[:100]}",
        })

    async def edit(
        self, sources: dict[str, str], instruction: str, sizes: dict[str, str],
        selection: Optional[tuple[Optional[str], Optional[str]]] = None,
    ) -> ImageResult:
        """Change the existing pictures as the user instructs: {size: current image path} -> new pictures.

        The image model edits the main picture (the square when a channel uses it) and the other shapes are fitted
        from the edited result; nothing is regenerated from scratch, so the rest of the design stays. The provider's own edit endpoint does the work; when the chosen
        model has none this raises ImageEditUnsupported (it never redraws the picture instead).
        """
        provider = self.provider_for(selection)
        if provider is None:
            raise ImageEditUnsupported("No image model is set up on this server, so pictures cannot be edited.")
        if not provider.supports_image_editing():
            raise ImageEditUnsupported(provider.edit_limitation())
        prompt = (
            "Edit this image exactly as instructed and keep everything else (composition, product, layout, wording) "
            "unchanged. Do not add watermarks, signatures or extra text unless asked. Instruction: " + instruction.strip()
        )

        # Only the main picture is edited (one image call); the other shapes are fitted from the result, as when drawing.
        main = base_size(sources)
        width, height = (int(v) for v in main.lower().split("x"))
        asked = native_size(width, height)
        try:
            source = resolve_media(sources[main], [self.settings.generated_images_dir, self.settings.upload_dir]).read_bytes()
            raw = await retry_async(lambda: provider.edit_image(source, prompt, asked), self.policy, label="image edit")
            main_path, main_info = store_generated_image(ensure_size(raw, width, height), self.settings.generated_images_dir)
            done = {main: (main_path, main_info)}
            edited = main_path.read_bytes()
            for size in sources:
                if size != main:
                    done[size] = self._fit_copy(edited, size, main, main_path, main_info)
        except (ImageEditUnsupported, UnsafePathError):
            raise
        except Exception as exc:
            log.warning("Image edit failed: %s", exc)
            return ImageResult(status=ImageStatus.FAILED, error=f"Image edit failed: {exc}")
        path, info = done[next(iter(done))]
        return ImageResult(
            status=ImageStatus.GENERATED,
            provider=provider.name,
            model=provider.model or None,
            path=media_key(path),
            mime_type=info.mime_type,
            width=info.width,
            height=info.height,
            size_bytes=info.size_bytes,
            concept=f"Edited: {instruction.strip()[:120]}",
            variants={platform: media_key(done[size][0]) for platform, size in sizes.items() if size in done},
        )

    async def _text_problems(self, raw: bytes, expected: list[str]) -> tuple[list[tuple[str, str]], list[str]]:
        """(misspelled approved words, unrequested words) found on the image."""
        read = await self._read_text(raw)
        return spelling_errors(read, expected), extra_words(read, expected)

    async def _check_spelling(
        self, raw: bytes, final_prompt: str, expected: list[str], size: Optional[str] = None,
        provider: Optional[ImageProvider] = None,
    ) -> tuple[bytes, list[str]]:
        """Read the image's words back; regenerate once if a word is garbled or unrequested text appears
        (for example gibberish on a phone screen or a fake watermark)."""
        if not expected:
            return raw, []
        try:
            errors, extras = await self._text_problems(raw, expected)
        except Exception as exc:  # the check is a safety net; never fail the image because of it
            log.warning("Could not read the text on the image: %s", exc)
            return raw, []
        score = lambda e, x: len(e) + (len(x) if len(x) >= MIN_EXTRA_WORDS else 0)  # noqa: E731
        if not score(errors, extras):
            return raw, []
        notes = []
        if errors:
            notes.append("it misspelled words (" + "; ".join(f"'{w}' must be '{r}'" for w, r in errors) + ")")
        if len(extras) >= MIN_EXTRA_WORDS:
            notes.append("it showed text that was not requested (" + ", ".join(f"'{w}'" for w in extras[:8]) + ")")
        log.info("Image text problems: %s; regenerating once", "; ".join(notes))
        retry_prompt = (
            f"{final_prompt}\nTEXT IS CRITICAL: a previous version failed because " + " and ".join(notes) + ". Write "
            "ONLY these texts, each exactly letter by letter: " + " | ".join(f'"{t}"' for t in expected) + ". Device "
            "screens, backgrounds and corners contain no letters, numbers, watermarks or signatures at all."
        )
        provider = provider or self.provider
        retried = await retry_async(lambda: provider.generate_image(retry_prompt, size), self.policy, label="image generation")
        try:
            retry_errors, retry_extras = await self._text_problems(retried, expected)
        except Exception:
            retry_errors, retry_extras = errors, extras
        if score(retry_errors, retry_extras) <= score(errors, extras):
            raw, errors, extras = retried, retry_errors, retry_extras
        warnings = []
        if errors:
            wrong = ", ".join(f"'{w}' (should be '{r}')" for w, r in errors)
            warnings.append(f"The image may contain misspelled words: {wrong}. Check it before approving.")
        if len(extras) >= MIN_EXTRA_WORDS:
            warnings.append(
                "The image may contain unrequested text: " + ", ".join(f"'{w}'" for w in extras[:8]) + ". Check it before approving."
            )
        return raw, warnings

    async def _read_text(self, raw: bytes) -> list[str]:
        """Transcribe the words drawn on an image with the vision LLM (downscaled to keep it cheap)."""
        from PIL import Image as PILImage

        with PILImage.open(io.BytesIO(raw)) as img:
            small = img.convert("RGB")
        small.thumbnail((1024, 1024))
        path = self.settings.generated_images_dir / f"check_{uuid.uuid4().hex}.jpg"
        small.save(path, "JPEG", quality=88)
        try:
            if self.runner is not None:  # injected runner (offline testing)
                result = await self._ask_once(READ_TEXT_PROMPT, ImageTextRead, [path])
            else:
                result = await self._transcribe(path)
        finally:
            path.unlink(missing_ok=True)
        return list(result.words)

    async def _transcribe(self, path) -> ImageTextRead:
        """Zero-temperature reader: it must copy the letters, not imagine them."""
        from agno.agent import Agent
        from agno.media import Image as AgnoImage

        if getattr(self, "_reader_agent", None) is None:
            model = self.model
            if dataclasses.is_dataclass(model) and hasattr(model, "temperature"):
                model = dataclasses.replace(model, temperature=0.0)
            self._reader_agent = Agent(
                name=f"{self.name} (text check)", model=model, output_schema=ImageTextRead, markdown=False, telemetry=False
            )
        run = await self._reader_agent.arun(READ_TEXT_PROMPT, images=[AgnoImage(filepath=str(path))])
        record_usage(f"{self.name} (text check)", getattr(run, "metrics", None))
        return coerce_output(run.content, ImageTextRead)
