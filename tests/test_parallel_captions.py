"""Captions are written while the image is made, and token counts stay right per step."""
from __future__ import annotations

import asyncio
import time
from datetime import datetime

from conftest import create_post, signup
from app.schemas.post_schema import ImageResult, ImageStatus
from app.utils.token_usage import UsageTracker


def _slow(container, image_seconds: float, caption_seconds: float, image_fails: bool = False):
    orchestrator = container.orchestrator
    real_captions = orchestrator.caption_generator.run

    async def image_run(*args, **kwargs):
        await asyncio.sleep(image_seconds)
        if image_fails:
            raise RuntimeError("image provider down")
        return ImageResult(status=ImageStatus.SKIPPED)

    async def captions_run(data):
        await asyncio.sleep(caption_seconds)
        return await real_captions(data)

    orchestrator.image_generator.run = image_run
    orchestrator.caption_generator.run = captions_run


def test_captions_are_written_while_the_image_is_made(client, container):
    _slow(container, image_seconds=1.0, caption_seconds=0.8)
    browser = signup(client, "parallel@example.com")
    started = time.monotonic()
    body = create_post(browser, topic="Team productivity")
    elapsed = time.monotonic() - started
    record = browser.get(f"/api/posts/{body['execution_id']}").json()
    t = {step: (datetime.fromisoformat(v["started_at"]), datetime.fromisoformat(v["finished_at"]))
         for step, v in record["step_timings"].items()}
    assert t["captions"][0] < t["image"][1], "captions started before the image was finished"
    assert record["steps"]["captions"] == "COMPLETED" and record["caption"]
    assert elapsed < 1.0 + 0.8, f"the steps overlapped (took {elapsed:.1f}s, one after the other would be 1.8s+)"


def test_a_failed_image_stops_the_captions(client, container):
    _slow(container, image_seconds=0.3, caption_seconds=5.0, image_fails=True)
    browser = signup(client, "parallel-fail@example.com")
    data = {"topic": "Team productivity", "platforms": ["linkedin"],
            "preferences": '{"image_mode": "generate", "allow_post_without_image": false}'}
    started = time.monotonic()
    r = browser.post("/api/posts/create", data=data, headers={"X-Requested-With": "fetch"})
    assert time.monotonic() - started < 4, "did not wait for the 5 s captions"
    record = browser.get(f"/api/posts/{r.json()['execution_id']}").json()
    assert record["status"] == "FAILED"
    assert record["steps"]["captions"] != "COMPLETED" and not record["caption"]


def test_each_step_counts_only_its_own_tokens_and_the_total_has_all():
    total = UsageTracker()
    image, captions = UsageTracker(parent=total), UsageTracker(parent=total)
    image.record("Image Generator Agent", 100, 50, 150)
    captions.record("Caption Generator Agent", 10, 5, 15)
    image.record("Image Generator Agent", 100, 50, 150)
    assert (image.total.total_tokens, image.total.calls) == (300, 2)
    assert (captions.total.total_tokens, captions.total.calls) == (15, 1)
    assert (total.total.total_tokens, total.total.calls) == (315, 3)
    assert set(total.by_source) == {"Image Generator Agent", "Caption Generator Agent"}
