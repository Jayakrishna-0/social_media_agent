"""Step 3 (AI suggests post ideas) and Step 5 (written content, then image creatives).

The LLM and the image models are fakes (they answer instantly and record what they were asked), so these tests prove the
workflow, the validation, the saved state and what is sent to the models: not the quality of real AI output.
"""
import json

import pytest
from fastapi.testclient import TestClient

from app.dependencies import build_container
from app.main import create_app
from app.schemas.idea_schema import CarouselPlan, CreativeDirection, IdeaSet
from app.schemas.post_schema import CaptionSet
from conftest import CSRF, FakeMailer, fake_output, make_settings, signup
from test_revise import FakeImages, _bytes, _png, _size


class RecordingImages(FakeImages):
    """FakeImages that also remembers every prompt it was asked to draw."""

    def __init__(self):
        super().__init__()
        self.prompts: list[str] = []

    async def generate(self, prompt, size=None):
        self.prompts.append(prompt)
        return await super().generate(prompt, size)

    @property
    def slide_prompts(self):
        return [p for p in self.prompts if p.startswith("Slide ")]

IDEAS = [
    ("Save an hour a day", "Show how teams reclaim time.", "Time saved per week", "Busy managers", "tips", "Time is the top pain."),
    ("Behind the scenes", "How the product is built.", "A day in the build team", "Curious customers", "storytelling", "Builds trust."),
    ("Launch week", "Announce the new dashboard.", "What is new and why it matters", "Existing users", "announcement", "News gets attention."),
    ("Myth: spreadsheets are enough", "Bust a common belief.", "Three limits of spreadsheets", "Operations teams", "myth-busting", "Debate drives comments."),
    ("Customer win", "A short success story.", "From chaos to calm in a month", "Prospects", "customer story", "Proof sells."),
]


def idea(i, title=None):
    t, d, a, aud, f, w = IDEAS[i % len(IDEAS)]
    return {"title": title or t, "description": d, "angle": a, "audience": aud, "format": f, "why_it_works": w}


WORDS = ["one", "two", "three", "four", "five"]  # slide headlines carry no digits: invented numbers are dropped


class Runner:
    """A fake LLM that records every prompt and answers the new schemas sensibly."""

    def __init__(self):
        self.prompts: list[tuple[str, str]] = []
        self.idea_calls = 0
        self.slides = 3

    async def __call__(self, agent, prompt, schema, images):
        self.prompts.append((schema.__name__, prompt))
        if schema is IdeaSet:
            self.idea_calls += 1
            if "ONE structured idea" in prompt:
                return {"ideas": [idea(0, "Your topic, developed")]}
            avoided = prompt.split("never repeat or reword these):", 1)[1] if "never repeat or reword these)" in prompt else ""
            fresh = [i for i in range(5) if IDEAS[i][0] not in avoided]
            return {"ideas": [idea(i) for i in fresh[:4]] or [idea(0)]}
        if schema is CarouselPlan:
            return {"style": "Deep blue background, white bold sans-serif type, round line icons", "alt_text": "A carousel",
                    "slides": [{"headline": f"Slide point {WORDS[n]}", "body": "A short line"} for n in range(self.slides)]}
        if schema is CaptionSet:  # a text of its own for every channel, like a real model writes
            return {"linkedin_caption": "Professional LinkedIn text about saving time.", "whatsapp_message": "Quick friendly WhatsApp note.",
                    "instagram_caption": "Lively Instagram caption with a hook.", "twitter_text": "One punchy line for X.",
                    "hashtags": ["#Productivity", "#Teams"], "description": "A post about saving time for busy teams."}
        if schema is CreativeDirection:
            return {"direction": "A modern blue promotional visual with the product in the centre and a clear call to action."}
        return fake_output(schema)

    def last(self, schema_name):
        return next(p for name, p in reversed(self.prompts) if name == schema_name)


@pytest.fixture
def env(tmp_path):
    settings = make_settings(tmp_path, image_text_check=False)
    runner, images = Runner(), RecordingImages()
    container = build_container(settings, runner=runner, image_provider=images, video_generator=None, mailer=FakeMailer())
    with TestClient(create_app(settings, container)) as client:
        client.container = container
        yield client, settings, runner, images


def post(browser, path, body=None):
    return browser.post(path, json=body if body is not None else {}, headers=CSRF)


def ideas_body(**extra):
    return {"platforms": ["linkedin", "instagram"], "product": "Task tracker", "objective": "Get demo bookings",
            "audience": "Operations managers", **extra}


def staged_post(browser, platforms=("linkedin", "twitter"), idea_obj=None, **prefs):
    prefs = {"image_mode": "none", "stage_images": True, "include_hashtags": True, "objective": "Get demo bookings",
             "idea": idea_obj or idea(0), **prefs}
    r = browser.post("/api/posts/create", data={"topic": (idea_obj or idea(0))["title"], "platforms": list(platforms),
                                                 "preferences": json.dumps(prefs), "review": "true"}, headers=CSRF)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "AWAITING_APPROVAL", r.text
    return browser.get(f"/api/posts/{r.json()['execution_id']}").json()


# ====================================================================== Step 3: ideas
def test_ideas_are_3_to_5_complete_and_different(env):
    client, *_ = env
    r = post(signup(client, "ideas@example.com"), "/api/posts/ideas", ideas_body())
    assert r.status_code == 200, r.text
    ideas = r.json()["ideas"]
    assert 3 <= len(ideas) <= 5
    assert len({i["title"] for i in ideas}) == len(ideas)
    for i in ideas:
        assert all(i[k].strip() for k in ("title", "description", "angle", "audience", "format", "why_it_works"))


def test_the_prompt_carries_the_campaign_context(env):
    client, _, runner, _ = env
    post(signup(client, "ctx@example.com"), "/api/posts/ideas", ideas_body(notes="Spring campaign"))
    prompt = runner.last("IdeaSet")
    for text in ("Task tracker", "Get demo bookings", "Operations managers", "Spring campaign", "linkedin, instagram"):
        assert text in prompt


def _site(monkeypatch, text="Acme sends invoices and chases late payments for freelancers."):
    from app.tools.website_tools import WebsiteContent

    async def fake_fetch(url, *a, **k):
        return WebsiteContent(url="https://acme.example/", title="Acme", site_name="Acme Invoices", text=text)

    monkeypatch.setattr("app.agents.orchestrator.fetch_website", fake_fetch)


def test_ideas_first_read_the_product_website(env, monkeypatch):
    client, _, runner, _ = env
    _site(monkeypatch)
    body = {"platforms": ["linkedin"], "website": "https://acme.example", "count": 3}
    r = post(signup(client, "site@example.com"), "/api/posts/ideas", body)
    assert r.status_code == 200, r.text
    assert len(r.json()["ideas"]) == 3
    prompt = runner.last("IdeaSet")
    assert "chases late payments for freelancers" in prompt and "Acme Invoices" in prompt
    assert "understand" in prompt.lower()


def test_ideas_from_the_users_own_text(env):
    client, _, runner, _ = env
    body = {"platforms": ["linkedin"], "text": "Our bakery launches sourdough subscriptions in May.", "count": 3}
    r = post(signup(client, "txt@example.com"), "/api/posts/ideas", body)
    assert r.status_code == 200 and len(r.json()["ideas"]) == 3
    assert "sourdough subscriptions" in runner.last("IdeaSet")


def test_ideas_from_an_unreadable_website_say_so(env, monkeypatch):
    client, *_ = env
    from app.tools.website_tools import WebsiteError

    async def broken(url, *a, **k):
        raise WebsiteError("The website could not be read")

    monkeypatch.setattr("app.agents.orchestrator.fetch_website", broken)
    r = post(signup(client, "bad@example.com"), "/api/posts/ideas", {"platforms": ["linkedin"], "website": "https://acme.example"})
    assert r.status_code == 400 and "could not be read" in r.text


def test_generate_more_avoids_what_was_already_suggested(env):
    client, _, runner, _ = env
    browser = signup(client, "more@example.com")
    first = post(browser, "/api/posts/ideas", ideas_body()).json()["ideas"]
    second = post(browser, "/api/posts/ideas", ideas_body(avoid=[i["title"] for i in first])).json()["ideas"]
    assert {i["title"] for i in first}.isdisjoint({i["title"] for i in second})
    assert all(i["title"] in runner.last("IdeaSet") for i in first)  # the model was told what to avoid


def test_repeated_ideas_are_filtered_out_even_if_the_model_repeats(env):
    client, _, runner, _ = env
    browser = signup(client, "dupe@example.com")

    async def stubborn(agent, prompt, schema, images):
        if schema is IdeaSet:
            return {"ideas": [idea(0), idea(0, "Save an hour a day!"), idea(1)]}
        return fake_output(schema)

    client.container.orchestrator.idea_suggester.runner = stubborn  # a model that keeps repeating itself
    r = post(browser, "/api/posts/ideas", ideas_body(avoid=["Save an hour a day"]))
    assert r.status_code == 200 and [i["title"] for i in r.json()["ideas"]] == ["Behind the scenes"]
    r = post(browser, "/api/posts/ideas", ideas_body(avoid=["Save an hour a day", "Behind the scenes"]))
    assert r.status_code == 400 and "could not find new ideas" in r.text.lower()


def test_own_topic_becomes_one_structured_idea(env):
    client, _, runner, _ = env
    r = post(signup(client, "own@example.com"), "/api/posts/ideas", ideas_body(own_topic="  Our summer sale for freelancers  "))
    assert r.status_code == 200, r.text
    assert len(r.json()["ideas"]) == 1 and r.json()["ideas"][0]["format"]
    assert "Our summer sale for freelancers" in runner.last("IdeaSet")


@pytest.mark.parametrize("bad", ["", "   "])
def test_empty_own_topic_is_rejected(env, bad):
    client, *_ = env
    r = post(signup(client, f"empty{len(bad)}@example.com"), "/api/posts/ideas", ideas_body(own_topic=bad))
    assert r.status_code == 422 and "Enter your topic" in r.text


def test_ideas_need_a_channel_and_a_login(env):
    client, *_ = env
    browser = signup(client, "nochan@example.com")
    assert post(browser, "/api/posts/ideas", {"platforms": []}).status_code == 422
    assert post(browser, "/api/posts/ideas", ideas_body(count=9)).status_code == 422
    assert TestClient(client.app).post("/api/posts/ideas", json=ideas_body(), headers=CSRF).status_code in (401, 403)


def test_the_chosen_idea_is_stored_and_drives_the_post(env):
    client, _, runner, _ = env
    chosen = idea(2)
    record = staged_post(signup(client, "chosen@example.com"), idea_obj=chosen)
    assert record["preferences"]["idea"]["title"] == chosen["title"]
    assert record["preferences"]["objective"] == "Get demo bookings"
    assert record["content_angle"] == chosen["angle"]  # the AI does not pick another angle
    writer = runner.last("ContentDraft")
    for text in (chosen["title"], chosen["angle"], chosen["audience"], chosen["format"], "Get demo bookings"):
        assert text in writer


# ====================================================================== Step 5A: written content
def test_text_is_written_first_without_an_image_and_every_field_is_there(env):
    client, _, _, images = env
    record = staged_post(signup(client, "text@example.com"), platforms=("linkedin", "instagram", "twitter", "whatsapp"))
    assert not images.calls and record["image_path"] is None
    assert record["content_approved"] is False
    assert record["content_headline"] and record["content_description"] == "A post about saving time for busy teams."
    payloads = record["pending_payloads"]
    assert set(payloads) >= {"linkedin", "instagram", "twitter", "whatsapp"}
    texts = [payloads[p]["text"] for p in ("linkedin", "instagram", "twitter", "whatsapp")]
    assert len(set(texts)) == 4  # a text per platform, not one copy
    assert payloads["instagram"]["image_path"] is None  # Instagram keeps its post until the picture exists


def test_edit_every_field_and_keep_each_platforms_own_text(env):
    client, *_ = env
    browser = signup(client, "fields@example.com")
    record = staged_post(browser, platforms=("linkedin", "twitter"))
    eid = record["execution_id"]
    r = browser.put(f"/api/posts/{eid}/content", json={
        "platform": "linkedin", "caption": "My LinkedIn caption", "hashtags": ["#One", "#Two"], "title": "My headline",
        "call_to_action": "Book a demo", "description": "A short description of the post"}, headers=CSRF)
    assert r.status_code == 200, r.text
    new = r.json()
    li = new["pending_payloads"]["linkedin"]
    assert "My LinkedIn caption" in li["text"] and "Book a demo" in li["text"] and "#One #Two" in li["text"]
    assert new["content_headline"] == "My headline"
    assert new["content_descriptions"]["linkedin"] == "A short description of the post"
    assert li["image_alt_text"] == "A short description of the post"
    assert new["pending_payloads"]["twitter"]["text"] == record["pending_payloads"]["twitter"]["text"]  # untouched


def test_regenerate_and_edit_with_ai_change_the_text_and_need_approval_again(env):
    client, _, runner, _ = env
    browser = signup(client, "regen-text@example.com")
    eid = staged_post(browser)["execution_id"]
    assert post(browser, f"/api/posts/{eid}/approve-content").json()["content_approved"] is True
    edited = post(browser, f"/api/posts/{eid}/edit-content", {"instruction": "Make it shorter"})
    assert edited.status_code == 200 and edited.json()["content_approved"] is False
    assert "Make it shorter" in runner.last("ContentDraft")
    post(browser, f"/api/posts/{eid}/approve-content")
    regen = post(browser, f"/api/posts/{eid}/regenerate-content", {"suggestion": "A friendlier tone"})
    assert regen.status_code == 200 and regen.json()["content_approved"] is False
    assert len(regen.json()["content_versions"]) >= 3


def test_nothing_is_posted_before_the_text_is_approved_and_an_instagram_image_exists(env):
    client, *_ = env
    browser = signup(client, "gate@example.com")
    eid = staged_post(browser, platforms=("linkedin", "instagram"))["execution_id"]
    r = post(browser, f"/api/posts/{eid}/approve")
    assert r.status_code == 409 and "Approve the written content" in r.text
    post(browser, f"/api/posts/{eid}/approve-content")
    r = post(browser, f"/api/posts/{eid}/approve")
    assert r.status_code == 409 and "Instagram needs an image" in r.text  # still waiting for approval, nothing sent
    assert browser.get(f"/api/posts/{eid}").json()["status"] == "AWAITING_APPROVAL"


# ====================================================================== Step 5B: image creatives
def test_images_wait_for_the_approved_text(env):
    client, _, _, images = env
    browser = signup(client, "wait@example.com")
    eid = staged_post(browser)["execution_id"]
    r = post(browser, f"/api/posts/{eid}/regenerate-image", {"creative_type": "ad"})
    assert r.status_code == 409 and "Approve the written content" in r.text
    assert not images.calls


@pytest.mark.parametrize("kind,style,label", [("ad", "poster", "Ad creative"), ("illustration", "illustration", "Illustration"),
                                               ("infographic", "infographic", "Infographic")])
def test_each_creative_type_is_made_in_the_platform_sizes_and_saved(env, kind, style, label):
    client, settings, runner, images = env
    browser = signup(client, f"type-{kind}@example.com")
    eid = staged_post(browser, platforms=("linkedin", "twitter"))["execution_id"]
    post(browser, f"/api/posts/{eid}/approve-content")
    r = post(browser, f"/api/posts/{eid}/regenerate-image", {"creative_type": kind})
    assert r.status_code == 200, r.text
    new = r.json()
    assert new["preferences"]["image_style"] == style and new["image_versions"][-1]["label"] == label
    assert _size(settings, new["pending_payloads"]["linkedin"]["image_path"]) == (1080, 1350)
    assert _size(settings, new["pending_payloads"]["twitter"]["image_path"]) == (1600, 900)
    planner = runner.last("ImagePrompt")
    assert ("INFOGRAPHIC" in planner) == (kind == "infographic")
    if kind == "illustration":
        assert "no text" in planner.lower()
    assert any("provider" in v for v in new["image_versions"])


def test_infographic_asks_for_a_structured_readable_layout(env):
    client, _, runner, images = env
    browser = signup(client, "info@example.com")
    eid = staged_post(browser, platforms=("linkedin",))["execution_id"]
    post(browser, f"/api/posts/{eid}/approve-content")
    post(browser, f"/api/posts/{eid}/regenerate-image", {"creative_type": "infographic"})
    planner = runner.last("ImagePrompt")
    assert "sections" in planner and "Readability" in planner


def test_the_users_creative_direction_is_followed_and_remembered(env):
    client, _, runner, _ = env
    browser = signup(client, "direction@example.com")
    eid = staged_post(browser, platforms=("linkedin",))["execution_id"]
    post(browser, f"/api/posts/{eid}/approve-content")
    direction = "A modern blue background, the product in the centre, clean typography and a clear call to action."
    r = post(browser, f"/api/posts/{eid}/regenerate-image", {"creative_type": "ad", "direction": direction})
    assert r.status_code == 200, r.text
    assert direction in runner.last("ImagePrompt")
    assert r.json()["preferences"]["creative_direction"] == direction


def test_a_suggested_creative_direction_comes_from_the_approved_text(env):
    client, _, runner, _ = env
    browser = signup(client, "suggest-dir@example.com")
    record = staged_post(browser, platforms=("linkedin",))
    r = post(browser, f"/api/posts/{record['execution_id']}/creative-direction", {"creative_type": "infographic"})
    assert r.status_code == 200 and r.json()["direction"].strip()
    prompt = runner.last("CreativeDirection")
    assert "INFOGRAPHIC" in prompt and record["content_headline"] in prompt
    assert post(browser, f"/api/posts/{record['execution_id']}/creative-direction", {"creative_type": "photo"}).status_code == 422


def test_carousel_makes_consistent_slides_and_keeps_them(env):
    client, settings, runner, images = env
    browser = signup(client, "carousel@example.com")
    eid = staged_post(browser, platforms=("linkedin", "twitter"))["execution_id"]
    post(browser, f"/api/posts/{eid}/approve-content")
    r = post(browser, f"/api/posts/{eid}/regenerate-image", {"creative_type": "carousel"})
    assert r.status_code == 200, r.text
    new = r.json()
    assert len(new["image_slides"]) == 3 and new["preferences"]["image_style"] == "carousel"
    assert new["image_versions"][-1]["label"] == "Carousel" and len(new["image_versions"][-1]["slides"]) == 3
    assert {_size(settings, p) for p in new["image_slides"]} == {(1080, 1350)}  # one size: the first channel's
    assert len({_bytes(settings, p) for p in new["image_slides"]}) == 3  # three different slides
    plan = runner.last("CarouselPlan")
    assert "ONE design system" in plan
    assert any("round line icons" in c for c in images.slide_prompts)  # every slide got the shared design system
    assert len(images.slide_prompts) == 3 and all("Slide point" in p for p in images.slide_prompts)
    assert new["pending_payloads"]["linkedin"]["image_path"]  # the cover is what the channels post
    assert _size(settings, new["pending_payloads"]["twitter"]["image_path"]) == (1600, 900)  # cover cropped to X
    assert any("cropped" in w for w in new["warnings"])
    for path in new["image_slides"]:  # the preview can load every slide
        assert browser.get("/api/media/generated_images/" + path.replace("\\", "/").rsplit("/", 1)[-1]).status_code == 200


def test_carousel_edit_changes_every_slide_and_restore_brings_the_old_ones_back(env):
    client, settings, runner, images = env
    browser = signup(client, "carousel-edit@example.com")
    eid = staged_post(browser, platforms=("linkedin",))["execution_id"]
    post(browser, f"/api/posts/{eid}/approve-content")
    made = post(browser, f"/api/posts/{eid}/regenerate-image", {"creative_type": "carousel"}).json()
    edited = post(browser, f"/api/posts/{eid}/edit-image", {"instruction": "Make the background green"})
    assert edited.status_code == 200, edited.text
    assert len(images.edits) == 3 and all("green" in i for i, _ in images.edits)  # one edit per slide
    assert len(edited.json()["image_slides"]) == 3 and edited.json()["image_slides"] != made["image_slides"]
    back = post(browser, f"/api/posts/{eid}/image-versions/{made['image_version_id']}/restore")
    assert back.status_code == 200 and back.json()["image_slides"] == made["image_slides"]


def test_a_carousel_that_cannot_be_planned_is_an_error_and_changes_nothing(env):
    client, _, runner, images = env
    runner.slides = 1
    browser = signup(client, "carousel-bad@example.com")
    eid = staged_post(browser, platforms=("linkedin",))["execution_id"]
    post(browser, f"/api/posts/{eid}/approve-content")
    r = post(browser, f"/api/posts/{eid}/regenerate-image", {"creative_type": "carousel"})
    assert r.status_code == 409 and "could not plan a carousel" in r.text
    assert not images.calls and browser.get(f"/api/posts/{eid}").json()["image_path"] is None


def test_upload_is_validated_previewed_and_cropped(env):
    client, settings, _, _ = env
    browser = signup(client, "upload5@example.com")
    eid = staged_post(browser, platforms=("linkedin", "twitter"))["execution_id"]
    ok = browser.post(f"/api/posts/{eid}/image", files={"image": ("mine.png", _png(1600, 900), "image/png")}, headers=CSRF)
    assert ok.status_code == 200 and ok.json()["image_status"] == "UPLOADED_REUSED"
    assert _size(settings, ok.json()["pending_payloads"]["linkedin"]["image_path"]) == (1080, 1350)
    bad = browser.post(f"/api/posts/{eid}/image", files={"image": ("x.txt", b"not an image", "text/plain")}, headers=CSRF)
    assert bad.status_code == 422
    huge = browser.post(f"/api/posts/{eid}/image", files={"image": ("big.png", b"\x89PNG" + b"0" * (30 * 1024 * 1024), "image/png")}, headers=CSRF)
    assert huge.status_code in (413, 422)


def test_no_image_removes_the_picture_keeps_history_and_protects_instagram(env):
    client, settings, _, _ = env
    browser = signup(client, "noimage@example.com")
    eid = staged_post(browser, platforms=("linkedin", "twitter"))["execution_id"]
    post(browser, f"/api/posts/{eid}/approve-content")
    made = post(browser, f"/api/posts/{eid}/regenerate-image", {"creative_type": "ad"}).json()
    gone = post(browser, f"/api/posts/{eid}/remove-image")
    assert gone.status_code == 200, gone.text
    assert gone.json()["image_path"] is None and gone.json()["pending_payloads"]["linkedin"]["image_path"] is None
    assert gone.json()["image_versions"][-1]["label"] == "No image" and len(gone.json()["image_versions"]) == 2  # the post began without a picture, so there is no "Original" one
    back = post(browser, f"/api/posts/{eid}/image-versions/{made['image_version_id']}/restore")
    assert back.json()["image_path"] and back.json()["pending_payloads"]["twitter"]["image_path"]
    ig = staged_post(browser, platforms=("linkedin", "instagram"))["execution_id"]
    assert post(browser, f"/api/posts/{ig}/remove-image").status_code == 409


def test_the_whole_text_first_flow_ends_in_a_post(env):
    client, settings, _, _ = env
    browser = signup(client, "end2end@example.com")
    eid = staged_post(browser, platforms=("linkedin", "twitter"))["execution_id"]
    post(browser, f"/api/posts/{eid}/approve-content")
    post(browser, f"/api/posts/{eid}/regenerate-image", {"creative_type": "infographic"})
    done = post(browser, f"/api/posts/{eid}/approve")
    assert done.status_code == 200, done.text
    assert done.json()["status"] in ("COMPLETED", "PARTIAL_SUCCESS")


def test_existing_posts_without_stages_still_work_unchanged(env):
    """A post made the old way (text and image together) needs no approval step and keeps its picture."""
    client, settings, _, images = env
    browser = signup(client, "classic@example.com")
    r = browser.post("/api/posts/create", data={"topic": "Team productivity", "platforms": ["linkedin"], "review": "true",
                     "preferences": json.dumps({"image_mode": "generate", "image_style": "illustration"})}, headers=CSRF)
    record = browser.get(f"/api/posts/{r.json()['execution_id']}").json()
    assert record["image_path"] and record["content_approved"] is False
    assert post(browser, f"/api/posts/{record['execution_id']}/regenerate-image").status_code == 200  # no approval gate
    assert post(browser, f"/api/posts/{record['execution_id']}/approve").status_code == 200
