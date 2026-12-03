"""Helpers for the Topic Selector: relevance and freshness filtering of candidate angles."""
from __future__ import annotations

from typing import Iterable, Optional

from app.utils.duplicate_checker import is_similar_angle, normalize_text


def format_used_angles(angles: Iterable[str]) -> str:
    items = [f"- {a}" for a in angles if a]
    return "\n".join(items) if items else "(none yet)"


def pick_fresh_angle(
    candidates: Iterable[str],
    used: list[str],
    threshold: float,
    topic: str,
) -> Optional[str]:
    """First candidate that is not similar to any used/blocked angle."""
    for candidate in candidates:
        candidate = (candidate or "").strip()
        if candidate and not is_similar_angle(candidate, used, threshold, topic):
            return candidate
    return None


def mentions_topic(angle: str, topic: str) -> bool:
    """Weak relevance check: the angle shares at least one significant word with the topic."""
    topic_words = {w for w in normalize_text(topic).split() if len(w) > 2}
    angle_words = set(normalize_text(angle).split())
    stems = {w.rstrip("s") for w in topic_words}
    return bool(topic_words & angle_words) or any(w.rstrip("s") in stems for w in angle_words)
