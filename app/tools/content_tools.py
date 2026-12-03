"""Helpers for the Content Writer: word limits and building 'avoid repeating' context."""
from __future__ import annotations

import re

from app.schemas.post_schema import ExecutionRecord


def word_count(text: str) -> int:
    return len(re.findall(r"\S+", text))


def trim_to_words(text: str, max_words: int) -> str:
    words = re.findall(r"\S+\s*", text)
    if len(words) <= max_words:
        return text
    trimmed = "".join(words[:max_words]).rstrip()
    sentence_end = max(trimmed.rfind("."), trimmed.rfind("!"), trimmed.rfind("?"))
    return trimmed[: sentence_end + 1] if sentence_end > len(trimmed) * 0.6 else trimmed + "…"


def previous_posts_digest(records: list[ExecutionRecord], max_items: int = 8, chars: int = 280) -> str:
    """Compact list of previous angles/openings the writer must not repeat."""
    lines = []
    for r in records[:max_items]:
        if not (r.content_angle or r.generated_content):
            continue
        opening = (r.generated_content or "").replace("\n", " ")[:chars]
        lines.append(f"- Angle: {r.content_angle or 'n/a'} | Opening: {opening}")
    return "\n".join(lines) if lines else "(no previous posts)"
