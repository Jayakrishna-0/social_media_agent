"""The image providers and models the studio knows (data only, so schemas and the API can use it without loading any client).

One place to add a provider or a model: add it here, then give the provider a class in app/tools/image_providers.py.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class ModelSpec:
    id: str
    label: str
    edit: bool  # the provider's own edit endpoint takes a picture plus an instruction
    note: str = ""


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    label: str
    key_setting: str  # the environment variable that holds the API key (the key itself is never exposed)
    default_model: str
    models: tuple[ModelSpec, ...]
    edit_note: str = ""  # why a model cannot edit (shown to the user)


CATALOG: dict[str, ProviderSpec] = {
    "openai": ProviderSpec(
        "openai", "OpenAI (GPT Image)", "OPENAI_API_KEY", "gpt-image-2",
        (
            ModelSpec("gpt-image-2", "GPT Image 2", True),
            ModelSpec("gpt-image-1", "GPT Image 1", True),
            ModelSpec("gpt-image-1-mini", "GPT Image 1 mini", True, "fixed sizes (1:1, 2:3, 3:2); other shapes are fitted"),
        ),
    ),
    "gemini": ProviderSpec(
        "gemini", "Google Gemini (Nano Banana)", "GEMINI_API_KEY", "gemini-nano-banana-2.1",
        (
            ModelSpec("gemini-nano-banana-2.1", "Nano Banana 2.1", True),
            ModelSpec("gemini-3.1-flash-image", "Gemini 3.1 Flash Image", True),
            ModelSpec("gemini-3-pro-image", "Gemini 3 Pro Image", True),
            ModelSpec("gemini-2.5-flash-image", "Gemini 2.5 Flash Image", True, "legacy"),
        ),
    ),
}


# Providers that were offered once and are gone. Posts saved with one of them keep working (they use the server default).
REMOVED_PROVIDERS = frozenset({"bfl", "stability"})


class ImageChoiceError(ValueError):
    """The provider or model the user picked is not one the studio knows."""


def normalize_selection(provider: Optional[str], model: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """(provider, model) as stored. Both None = the server default. A provider alone = that provider's default model."""
    provider = (provider or "").strip().lower() or None
    model = (model or "").strip() or None
    if provider is None:
        if model:
            raise ImageChoiceError("Choose an image provider together with the model")
        return None, None
    spec = CATALOG.get(provider)
    if spec is None:
        raise ImageChoiceError(f"Unknown image provider '{provider}'. Choose one of: {', '.join(CATALOG)}")
    if model is None:
        return provider, spec.default_model
    if model not in {m.id for m in spec.models}:
        raise ImageChoiceError(f"{spec.label} has no image model '{model}'. Choose one of: {', '.join(m.id for m in spec.models)}")
    return provider, model


def model_spec(provider: str, model: str) -> Optional[ModelSpec]:
    spec = CATALOG.get(provider)
    return next((m for m in spec.models if m.id == model), None) if spec else None


# ---- aspect ratios -------------------------------------------------------
def ratio_value(ratio: str) -> float:
    width, height = ratio.split(":")
    return int(width) / int(height)


def closest_ratio(size: str, ratios: list[str]) -> str:
    """The supported ratio closest in shape to a "WIDTHxHEIGHT" size."""
    width, height = (int(v) for v in size.lower().split("x"))
    target = width / height
    return min(ratios, key=lambda r: abs(math.log(ratio_value(r) / target)))
