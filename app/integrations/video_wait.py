"""Wait for a platform to finish processing an uploaded video before it is posted."""
from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable, Optional

from app.utils.retry_handler import PermanentError

READY = {"available", "succeeded", "ready", "finished", "processed", "complete", "completed"}
FAILED = {"failed", "processing_failed", "error", "client_error"}


async def wait_until_ready(check: Callable[[], Awaitable[Optional[str]]], timeout: float, interval: float = 4.0) -> None:
    """Poll ``check`` (returns the platform's status word, or None when it reports none) until ready.

    No status at all means the platform does not report processing: return and let the post decide.
    """
    deadline = time.monotonic() + timeout
    while True:
        status = (await check() or "").strip().lower()
        if not status or status in READY:
            return
        if status in FAILED or "fail" in status:
            raise PermanentError(f"the platform could not process the video (status {status})")
        if time.monotonic() >= deadline:
            raise PermanentError(f"the video was still processing after {timeout:.0f} s (status {status})")
        await asyncio.sleep(interval)
