"""Per-execution token accounting.

The Orchestrator installs a ``UsageTracker`` in a context variable for each execution; every
LLM call (agents, including retries) and image-API call records its usage into it. Tasks spawned
inside the execution inherit the same tracker object.
"""
from __future__ import annotations

import contextvars
from dataclasses import dataclass, field
from typing import Any, Optional

from app.utils.logger import get_logger

log = get_logger("app.tokens")


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    calls: int = 0

    def add(self, input_tokens: int, output_tokens: int, total_tokens: int, calls: int = 1) -> None:
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.total_tokens += total_tokens
        self.calls += calls

    def minus(self, other: "Usage") -> "Usage":
        return Usage(
            self.input_tokens - other.input_tokens,
            self.output_tokens - other.output_tokens,
            self.total_tokens - other.total_tokens,
            self.calls - other.calls,
        )

    def copy(self) -> "Usage":
        return Usage(self.input_tokens, self.output_tokens, self.total_tokens, self.calls)

    def describe(self) -> str:
        return f"in={self.input_tokens:,} out={self.output_tokens:,} total={self.total_tokens:,} (calls={self.calls})"


@dataclass
class UsageTracker:
    total: Usage = field(default_factory=Usage)
    by_source: dict[str, Usage] = field(default_factory=dict)
    # A step's own tracker passes everything on to the execution's tracker, so steps that run at the
    # same time (image and captions) each count only their own calls while the totals stay complete.
    parent: Optional["UsageTracker"] = None

    def record(self, source: str, input_tokens: int, output_tokens: int, total_tokens: int) -> None:
        self.total.add(input_tokens, output_tokens, total_tokens)
        self.by_source.setdefault(source, Usage()).add(input_tokens, output_tokens, total_tokens)
        if self.parent is not None:
            self.parent.record(source, input_tokens, output_tokens, total_tokens)

    def snapshot(self) -> Usage:
        return self.total.copy()


usage_tracker_var: contextvars.ContextVar[Optional[UsageTracker]] = contextvars.ContextVar("usage_tracker", default=None)


def _as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def extract_usage(metrics: Any) -> Optional[tuple[int, int, int]]:
    """Read (input, output, total) tokens from an Agno RunMetrics / OpenAI usage object or dict."""
    if metrics is None:
        return None
    get = metrics.get if isinstance(metrics, dict) else (lambda k: getattr(metrics, k, None))
    input_tokens = _as_int(get("input_tokens") or get("prompt_tokens"))
    output_tokens = _as_int(get("output_tokens") or get("completion_tokens"))
    total_tokens = _as_int(get("total_tokens")) or input_tokens + output_tokens
    return input_tokens, output_tokens, total_tokens


def record_usage(source: str, metrics: Any) -> None:
    usage = extract_usage(metrics)
    if usage is None:
        log.debug("%s: provider returned no token usage", source)
        usage = (0, 0, 0)
    tracker = usage_tracker_var.get()
    if tracker is not None:
        tracker.record(source, *usage)
    log.info("LLM call %-24s tokens in=%s out=%s total=%s", source, f"{usage[0]:,}", f"{usage[1]:,}", f"{usage[2]:,}")
