"""Retry with exponential backoff that never blindly retries permanent or ambiguous failures."""
from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional, TypeVar

from app.utils.logger import get_logger

T = TypeVar("T")
log = get_logger(__name__)


class TransientError(RuntimeError):
    """Safe to retry: the operation is known not to have taken effect (or is idempotent)."""


class PermanentError(RuntimeError):
    """Validation / configuration problems. Retrying will not help."""


class AuthError(PermanentError):
    """Authentication or authorization failure."""


class AmbiguousError(RuntimeError):
    """The request may have taken effect (e.g. timeout after send). Never auto-retried."""


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay: float = 1.0
    max_delay: float = 30.0
    multiplier: float = 2.0
    jitter: float = 0.2

    def delay_for(self, attempt: int) -> float:
        delay = min(self.max_delay, self.base_delay * (self.multiplier ** (attempt - 1)))
        return max(0.0, delay * (1 + random.uniform(-self.jitter, self.jitter)))


def default_should_retry(exc: BaseException) -> bool:
    if isinstance(exc, (PermanentError, AmbiguousError, asyncio.CancelledError)):
        return False
    if isinstance(exc, TransientError):
        return True
    # Unknown errors from LLM/search SDKs (network, 5xx, rate limits) are treated as transient.
    return isinstance(exc, (ConnectionError, OSError)) or exc.__class__.__name__ in {
        "APIConnectionError",
        "RateLimitError",
        "InternalServerError",
        "APITimeoutError",
        "ModelProviderError",
        "ConnectError",
        "ReadTimeout",
    }


async def retry_async(
    fn: Callable[[], Awaitable[T]],
    policy: RetryPolicy,
    *,
    should_retry: Callable[[BaseException], bool] = default_should_retry,
    on_attempt: Optional[Callable[[int], None]] = None,
    label: str = "operation",
) -> T:
    attempt = 0
    while True:
        attempt += 1
        if on_attempt:
            on_attempt(attempt)
        try:
            return await fn()
        except BaseException as exc:
            if attempt >= policy.max_attempts or not should_retry(exc):
                raise
            delay = policy.delay_for(attempt)
            log.warning("%s failed (attempt %d/%d): %s; retrying in %.1fs", label, attempt, policy.max_attempts, exc, delay)
            await asyncio.sleep(delay)
