"""Every workflow step a post runs records when it started, when it finished and how long it took."""
from __future__ import annotations

from datetime import datetime

from conftest import create_post, signup


def test_each_step_a_post_runs_has_its_timing(client):
    browser = signup(client, "timings@example.com")
    body = create_post(browser, topic="Team productivity")
    record = browser.get(f"/api/posts/{body['execution_id']}").json()

    ran = [step for step, state in record["steps"].items() if state in ("COMPLETED", "FAILED")]
    assert {"topic_selection", "content", "captions", "formatting"} <= set(ran)
    for step in ran:
        timing = record["step_timings"][step]
        started, finished = datetime.fromisoformat(timing["started_at"]), datetime.fromisoformat(timing["finished_at"])
        assert finished >= started and timing["seconds"] >= 0 and timing["error"] is None, step
    # a step that started and then decided to skip (no video wanted, nothing to publish) is timed too;
    # a step that never started has no timing
    assert all(record["steps"][step] in ("COMPLETED", "FAILED", "SKIPPED") for step in record["step_timings"])
