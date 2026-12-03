"""Content fingerprinting and similarity checks used for duplicate prevention."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Iterable, Optional

_WORD_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    "a an and are as at be by for from has have in into is it its of on or that the this to with "
    "how why what when your you our we their they can will about".split()
)


def normalize_text(text: str) -> str:
    text = re.sub(r"#\w+", " ", text.lower())  # hashtags do not make content fresh
    return " ".join(_WORD_RE.findall(text))


def normalize_topic_key(topic: str) -> str:
    return " ".join(_WORD_RE.findall(topic.lower()))


def fingerprint(text: str) -> str:
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def _shingles(text: str, size: int = 3) -> set[tuple[str, ...]]:
    words = normalize_text(text).split()
    if len(words) < size:
        return {tuple(words)} if words else set()
    return {tuple(words[i : i + size]) for i in range(len(words) - size + 1)}


def _jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def content_similarity(a: str, b: str) -> float:
    """Blend of 3-word shingle overlap and vocabulary overlap, in [0, 1]."""
    shingle_sim = _jaccard(_shingles(a), _shingles(b))
    vocab_a = set(normalize_text(a).split()) - _STOPWORDS
    vocab_b = set(normalize_text(b).split()) - _STOPWORDS
    return max(shingle_sim, 0.6 * _jaccard(vocab_a, vocab_b) + 0.4 * shingle_sim)


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def _angle_terms(text: str, ignore: set[str]) -> set[str]:
    return {_stem(w) for w in normalize_text(text).split()} - _STOPWORDS - ignore


def angle_similarity(a: str, b: str, topic: str = "") -> float:
    """Jaccard similarity of two angles, ignoring words from the shared original topic."""
    ignore = {_stem(w) for w in normalize_text(topic).split()}
    ta, tb = _angle_terms(a, ignore), _angle_terms(b, ignore)
    if not ta or not tb:
        return 1.0 if normalize_text(a) == normalize_text(b) else 0.0
    return _jaccard(ta, tb)


@dataclass
class DuplicateCheck:
    is_duplicate: bool
    max_similarity: float
    matched_id: Optional[str] = None
    reason: str = ""


def check_duplicate(
    text: str,
    previous: Iterable[tuple[str, str]],
    threshold: float,
) -> DuplicateCheck:
    """Compare ``text`` against ``(id, content)`` pairs. Exact fingerprint match is always a duplicate."""
    fp = fingerprint(text)
    best, best_id = 0.0, None
    for prev_id, prev_text in previous:
        if not prev_text:
            continue
        if fingerprint(prev_text) == fp:
            return DuplicateCheck(True, 1.0, prev_id, "identical content fingerprint")
        sim = content_similarity(text, prev_text)
        if sim > best:
            best, best_id = sim, prev_id
    if best >= threshold:
        return DuplicateCheck(True, best, best_id, f"similarity {best:.2f} >= {threshold:.2f}")
    return DuplicateCheck(False, best, best_id)


def is_similar_angle(angle: str, used: Iterable[str], threshold: float, topic: str = "") -> Optional[str]:
    for prev in used:
        if prev and angle_similarity(angle, prev, topic) >= threshold:
            return prev
    return None
