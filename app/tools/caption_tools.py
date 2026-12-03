"""Hashtag normalisation and emoji control for captions."""
from __future__ import annotations

import re

_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002700-\U000027BF\U0001F000-\U0001F2FF\U00002600-\U000026FF\U0001F900-\U0001F9FF]"
    "️?"
)
EMOJI_LIMITS = {"none": 0, "minimal": 2, "moderate": 5}


def normalize_hashtags(tags: list[str], limit: int) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for tag in tags:
        words = re.findall(r"[A-Za-z0-9]+", tag)
        if not words:
            continue
        if len(words) == 1:
            body = words[0]
        else:
            body = "".join(w if w.isupper() else w[:1].upper() + w[1:] for w in words)
        if body.isdigit() or len(body) > 40:
            continue
        key = body.lower()
        if key not in seen:
            seen.add(key)
            result.append(f"#{body}")
        if len(result) >= limit:
            break
    return result


def strip_hashtags(text: str) -> str:
    return re.sub(r"(?<!\w)#\w+", "", text).strip()


def limit_emojis(text: str, level: str) -> str:
    allowed = EMOJI_LIMITS.get(level, 2)
    count = 0

    def repl(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return match.group(0) if count <= allowed else ""

    return re.sub(r"[ \t]{2,}", " ", _EMOJI_RE.sub(repl, text))


def count_emojis(text: str) -> int:
    return len(_EMOJI_RE.findall(text))
