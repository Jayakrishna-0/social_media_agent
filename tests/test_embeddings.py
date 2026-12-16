"""Meaning-based checks and hybrid search (PostgreSQL + pgvector), with a small stand-in embedder.

FakeEmbedder maps a few synonyms to one concept ("save time" ~ "work faster", "cost" ~ "pricing"),
so these tests show the database paths catching what word matching misses. Needs TEST_DATABASE_URL.
"""
from __future__ import annotations

import hashlib
import math
import re
import uuid

import pytest
from fastapi.testclient import TestClient

from conftest import TEST_DATABASE_URL, FakeMailer, fake_runner
from app.dependencies import build_container
from app.main import create_app
from app.schemas.idea_schema import ContentIdea
from app.schemas.input_schema import InputType
from app.schemas.post_schema import ExecutionRecord, ExecutionStatus, ExecutionType
from app.storage.base_storage import Collection
from app.utils.duplicate_checker import is_similar_angle

pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="set TEST_DATABASE_URL to run PostgreSQL tests")

CONCEPTS = {
    "save": "speed", "saving": "speed", "saves": "speed", "faster": "speed", "quick": "speed", "quicker": "speed",
    "time": "speed", "hours": "speed", "working": "speed", "work": "speed",
    "team": "group", "teams": "group", "groups": "group", "group": "group", "people": "group",
    "pricing": "price", "price": "price", "prices": "price", "cost": "price", "costs": "price", "plans": "price",
    "fees": "price",
}
STOP = {"a", "an", "the", "how", "can", "to", "of", "for", "and", "with", "your", "our", "in", "on", "is", "ways", "5"}


class FakeEmbedder:
    model_name = "fake-embedder"
    available = True

    def __init__(self):
        self.calls = 0

    def encode(self, texts, kind="similarity"):
        self.calls += 1
        out = []
        for text in texts:
            vec = [0.0] * 768
            for word in re.findall(r"[a-z0-9]+", text.lower()):
                if word in STOP:
                    continue
                concept = CONCEPTS.get(word, word)
                vec[int(hashlib.md5(concept.encode()).hexdigest(), 16) % 768] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out


@pytest.fixture
def app(settings):
    embedder = FakeEmbedder()
    container = build_container(settings, runner=fake_runner, image_provider=None, video_generator=None,
                                mailer=FakeMailer(), embedder=embedder)
    with TestClient(create_app(settings, container)) as client:
        yield client, container, embedder


def _post(client, container, angle, content=None, topic="Team productivity", status=ExecutionStatus.COMPLETED):
    record = ExecutionRecord(execution_id=f"exe_{uuid.uuid4().hex[:16]}", execution_type=ExecutionType.ONE_TIME,
                             input_type=InputType.TOPIC, original_topic=topic, topic_key=topic.lower(),
                             content_angle=angle, generated_content=content, status=status)
    client.portal.call(container.history.save, record)
    client.portal.call(container.semantic.refresh_posts, [record.execution_id])
    return record


def test_a_reworded_angle_is_rejected_that_word_matching_lets_through(app):
    client, container, _ = app
    _post(client, container, "5 ways teams save time")
    new = _post(client, container, None, status=ExecutionStatus.RUNNING)
    reworded = "How groups can work faster"
    assert is_similar_angle(reworded, ["5 ways teams save time"], 0.6, "Team productivity") is None  # words: different
    conflict = client.portal.call(lambda: container.history.reserve_angle(
        new.execution_id, "Team productivity", reworded, lookback=30, threshold=0.6))
    assert conflict == "5 ways teams save time"  # meaning: the same
    fresh = client.portal.call(lambda: container.history.reserve_angle(
        new.execution_id, "Team productivity", "Hiring your first designer", lookback=30, threshold=0.6))
    assert fresh is None


def test_a_rewritten_post_counts_as_a_duplicate(app):
    client, container, _ = app
    old = _post(client, container, "Speed", content="Teams save hours every week with quick reporting")
    other = _post(client, container, "Pricing", content="Our pricing plans explained")
    # different words, same meaning: teams -> groups, save hours -> work faster
    hit = client.portal.call(container.semantic.content_duplicate, "Groups work faster every week with quicker reporting",
                             [old.execution_id, other.execution_id])
    assert hit is not None and hit[0] == old.execution_id
    assert client.portal.call(container.semantic.content_duplicate, "A new office opened in Pune",
                              [old.execution_id, other.execution_id]) is None


def test_changing_the_text_clears_its_embedding(app):
    client, container, _ = app
    record = _post(client, container, "5 ways teams save time", content="Body one")
    sql = "SELECT angle_embedding IS NOT NULL AS a, content_embedding IS NOT NULL AS c FROM posts WHERE execution_id = %s"
    assert client.portal.call(container.semantic.query, sql, (record.execution_id,)) == [{"a": True, "c": True}]

    client.portal.call(container.history.storage.mutate, Collection.HISTORY,
                       lambda items: items[record.execution_id].update(content_angle="A completely different angle"))
    assert client.portal.call(container.semantic.query, sql, (record.execution_id,)) == [{"a": False, "c": True}]


def test_hybrid_search_finds_posts_by_meaning_and_by_words(app):
    client, container, _ = app
    speed = _post(client, container, "Weekly reports", content="Teams save hours with automated weekly reports")
    price = _post(client, container, "Pricing", content="Our pricing plans for small businesses")
    _post(client, container, "Office", content="We opened a new office in Pune")
    by_meaning = client.portal.call(container.semantic.search_posts, "work faster", 5)
    assert by_meaning[0][0] == speed.execution_id
    by_word = client.portal.call(container.semantic.search_posts, "pricing", 5)
    assert by_word[0][0] == price.execution_id
    r = client.get("/api/posts/search", params={"q": "what does it cost"}, headers={"X-API-Key": "admin-test-key"})
    assert r.status_code == 200 and r.json()[0]["execution_id"] == price.execution_id


def test_ideas_shown_before_are_not_suggested_again_in_other_words(app):
    client, container, _ = app
    semantic = container.semantic
    idea = lambda title, angle: ContentIdea(title=title, description="d", angle=angle, audience="a",
                                            format="tips", why_it_works="w")
    client.portal.call(semantic.remember_ideas, [idea("Save time with automation", "Teams save hours")])
    fresh, repeats = client.portal.call(semantic.new_ideas, [
        idea("Work faster using automation", "Groups work quicker"), idea("Our pricing explained", "Plans and fees")])
    assert repeats == ["Work faster using automation"]
    assert [i.title for i in fresh] == ["Our pricing explained"]


def test_the_writer_gets_the_passages_relevant_to_the_post(app):
    client, container, _ = app
    filler = " It is described in more detail on the page, with examples and screenshots." * 5
    paragraphs = ["Acme builds reporting software for agencies." + filler,
                  "Our pricing plans start at $20 a month, with no setup fees." + filler,
                  "Teams save hours every week because reports build themselves." + filler,
                  "We were founded in 2019 in Pune." + filler]
    assert client.portal.call(container.semantic.store_page, "https://acme.test", "\n\n".join(paragraphs)) == 4
    passages = client.portal.call(container.semantic.relevant_passages, "https://acme.test", "what does it cost", 450)
    assert passages.startswith("Our pricing plans") and "Pune" not in passages
    # a second visit with changed text replaces the old passages
    client.portal.call(container.semantic.store_page, "https://acme.test", "Acme now costs $25 a month.")
    rows = client.portal.call(container.semantic.query, "SELECT content FROM brand_knowledge_chunks", None)
    assert [r["content"] for r in rows] == ["Acme now costs $25 a month."]


def test_a_whole_post_runs_with_embeddings_on_and_gets_embedded(app):
    import time

    from conftest import create_post, signup

    client, container, embedder = app
    browser = signup(client, "embed-flow@example.com")
    body = create_post(browser, topic="Team productivity")
    eid = body["execution_id"]
    deadline = time.time() + 20
    rows = []
    while time.time() < deadline:
        rows = client.portal.call(container.semantic.query,
                                  "SELECT angle_embedding IS NOT NULL AS a, content_embedding IS NOT NULL AS c, "
                                  "embedding_model FROM posts WHERE execution_id = %s", (eid,))
        if rows and rows[0]["a"] and rows[0]["c"]:
            break
        time.sleep(0.2)
    assert rows == [{"a": True, "c": True, "embedding_model": "fake-embedder"}], "filled in the background after saving"
    assert embedder.calls > 0
    found = browser.get("/api/posts/search", params={"q": "team productivity"}, headers={"X-Requested-With": "fetch"})
    assert found.status_code == 200 and [p["execution_id"] for p in found.json()] == [eid]


def test_without_a_model_everything_falls_back_to_word_matching(app):
    client, container, embedder = app
    record = _post(client, container, "5 ways teams save time")
    embedder.available = False  # e.g. the gated model could not be downloaded
    new = _post(client, container, None, status=ExecutionStatus.RUNNING)
    assert client.portal.call(lambda: container.history.reserve_angle(
        new.execution_id, "Team productivity", "How groups can work faster", lookback=30, threshold=0.6)) is None
    assert client.portal.call(container.semantic.search_posts, "teams", 5)[0][0] == record.execution_id  # keywords still work
