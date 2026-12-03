"""Platform image formats, and the review step: edit / regenerate for the picture and the text, with revert."""
import io
import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.dependencies import build_container
from app.main import create_app
from app.tools.image_tools import ImageEditUnsupported, ImageProvider
from conftest import CSRF, FakeMailer, fake_runner, make_settings, signup

ALL = ("linkedin", "instagram", "twitter", "whatsapp")


def _png(width, height, color=(200, 60, 90)):
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, "PNG")
    return buf.getvalue()


class FakeImages(ImageProvider):
    """Draws a flat picture at the size it is asked for (a different colour every time)."""

    name = "fake"
    model = "fake-model"
    supports_edit = True

    def __init__(self, wrong_shape=False):
        self.calls: list[str] = []
        self.edits: list[tuple[str, str]] = []
        self.wrong_shape = wrong_shape  # a model that ignores the size and always draws a square

    async def generate(self, prompt: str, size=None) -> bytes:
        self.calls.append(size)
        width, height = (1024, 1024) if self.wrong_shape else (int(v) for v in size.split("x"))
        return _png(width, height, ((len(self.calls) * 37) % 200, 60, 90))

    async def edit(self, image: bytes, instruction: str, size=None) -> bytes:
        self.edits.append((instruction, size))
        width, height = (int(v) for v in size.split("x"))
        return _png(width, height, (10, 200, 60))


class NoEditImages(FakeImages):
    supports_edit = False

    async def edit(self, image, instruction, size=None):
        raise ImageEditUnsupported("The image model cannot edit images")


def _studio(tmp_path, provider):
    settings = make_settings(tmp_path, image_text_check=False)
    container = build_container(settings, runner=fake_runner, image_provider=provider, video_generator=None, mailer=FakeMailer())
    return TestClient(create_app(settings, container)), settings


@pytest.fixture
def images():
    return FakeImages()


@pytest.fixture
def studio(tmp_path, images):
    client, settings = _studio(tmp_path, images)
    with client as c:
        yield c, settings


def _create(browser, platforms=ALL, formats=None, expect=200):
    prefs = {"image_mode": "generate", "image_style": "illustration", "include_hashtags": True}
    if formats is not None:
        prefs["image_formats"] = formats
    r = browser.post("/api/posts/create", data={"topic": "Team productivity", "platforms": list(platforms),
                                                 "preferences": json.dumps(prefs), "review": "true"}, headers=CSRF)
    if expect != 200:
        assert r.status_code == expect, r.text
        return r
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "AWAITING_APPROVAL", r.text
    return browser.get(f"/api/posts/{r.json()['execution_id']}").json()


def _size(settings, relative_path):
    with Image.open(settings.generated_images_dir.parent / relative_path) as img:
        return img.size


def _bytes(settings, relative_path):
    return (settings.generated_images_dir.parent / relative_path).read_bytes()


def _assert_sizes(settings, record, expected):
    for platform, size in expected.items():
        assert _size(settings, record["pending_payloads"][platform]["image_path"]) == size, platform


# ------------------------------------------------------------------ formats and exact sizes
@pytest.mark.parametrize("platform,fmt,expected", [
    ("linkedin", None, (1080, 1350)),
    ("instagram", None, (1080, 1350)),
    ("whatsapp", None, (1080, 1080)),
    ("twitter", None, (1600, 900)),
    ("instagram", "story", (1080, 1920)),
    ("whatsapp", "status", (1080, 1920)),
    ("linkedin", "square", (1080, 1080)),
    ("twitter", "square", (1080, 1080)),
    ("instagram", "square", (1080, 1080)),
])
def test_each_platform_and_format_has_its_exact_size(studio, platform, fmt, expected):
    client, settings = studio
    browser = signup(client, f"fmt-{platform}-{fmt}@example.com")
    record = _create(browser, platforms=(platform,), formats={platform: fmt} if fmt else None)
    _assert_sizes(settings, record, {platform: expected})


def test_x_is_accepted_as_an_alias_for_twitter(studio):
    client, settings = studio
    record = _create(signup(client, "alias@example.com"), platforms=("twitter",), formats={"x": "square"})
    _assert_sizes(settings, record, {"twitter": (1080, 1080)})


def test_a_model_that_ignores_the_size_is_still_fitted_exactly(tmp_path):
    client, settings = _studio(tmp_path, FakeImages(wrong_shape=True))
    with client as c:
        record = _create(signup(c, "wrong@example.com"), platforms=("twitter", "instagram"))
        _assert_sizes(settings, record, {"twitter": (1600, 900), "instagram": (1080, 1350)})


def test_models_get_a_size_they_accept_and_equal_formats_share_one_image(studio, images):
    client, _ = studio
    _create(signup(client, "native@example.com"), platforms=ALL)
    # linkedin and instagram share the 4:5 picture: three images, each asked at a multiple of 16
    assert sorted(images.calls) == sorted(["1088x1360", "1088x1088", "1600x896"])


@pytest.mark.parametrize("formats", [{"instagram": "banner"}, {"myspace": "default"}, {"whatsapp": "story"}, {"linkedin": "status"}])
def test_invalid_platform_or_format_is_a_validation_error(studio, formats):
    client, _ = studio
    email = "bad-" + "-".join(f"{k}{v}" for k, v in formats.items()) + "@example.com"
    r = _create(signup(client, email), platforms=("instagram",), formats=formats, expect=422)
    assert "image format" in r.text or "Unsupported platform" in r.text


def test_the_format_catalogue_is_served_from_one_table(studio):
    client, _ = studio
    body = signup(client, "catalogue@example.com").get("/api/posts/image-formats").json()
    assert body["platforms"]["instagram"]["story"] == {"width": 1080, "height": 1920, "ratio": "9:16", "label": "Story / Reel"}
    assert body["platforms"]["twitter"]["default"]["ratio"] == "16:9"
    assert body["edit_supported"] is True and body["default_format"] == "default"


# ------------------------------------------------------------------ regenerate / edit image
def test_regenerate_image_keeps_text_and_exact_sizes_and_keeps_the_old_picture(studio):
    client, settings = studio
    browser = signup(client, "regen@example.com")
    record = _create(browser, platforms=("linkedin", "twitter"))
    eid = record["execution_id"]
    r = browser.post(f"/api/posts/{eid}/regenerate-image", json={"suggestion": "A blue office scene"}, headers=CSRF)
    assert r.status_code == 200, r.text
    new = r.json()
    _assert_sizes(settings, new, {"linkedin": (1080, 1350), "twitter": (1600, 900)})
    assert new["pending_payloads"]["linkedin"]["text"] == record["pending_payloads"]["linkedin"]["text"]
    assert _bytes(settings, new["pending_payloads"]["linkedin"]["image_path"]) != \
        _bytes(settings, record["pending_payloads"]["linkedin"]["image_path"])
    assert [v["label"] for v in new["image_versions"]] == ["Original", "Regenerated"]
    again = browser.post(f"/api/posts/{eid}/regenerate-image", json={}, headers=CSRF).json()  # more alternatives
    assert len(again["image_versions"]) == 3


def test_regenerate_image_in_another_format(studio):
    client, settings = studio
    browser = signup(client, "reformat@example.com")
    record = _create(browser, platforms=("instagram",))
    eid = record["execution_id"]
    r = browser.post(f"/api/posts/{eid}/regenerate-image", json={"formats": {"instagram": "story"}}, headers=CSRF)
    assert r.status_code == 200, r.text
    _assert_sizes(settings, r.json(), {"instagram": (1080, 1920)})
    assert r.json()["preferences"]["image_formats"] == {"instagram": "story"}
    back = browser.post(f"/api/posts/{eid}/regenerate-image", json={"formats": {"instagram": "default"}}, headers=CSRF)
    _assert_sizes(settings, back.json(), {"instagram": (1080, 1350)})
    assert back.json()["preferences"]["image_formats"] == {}
    bad = browser.post(f"/api/posts/{eid}/regenerate-image", json={"formats": {"instagram": "nope"}}, headers=CSRF)
    assert bad.status_code == 422


def test_edit_image_sends_the_instruction_and_keeps_the_original(studio, images):
    client, settings = studio
    browser = signup(client, "editimg@example.com")
    record = _create(browser, platforms=("linkedin", "twitter"))
    eid = record["execution_id"]
    before = _bytes(settings, record["pending_payloads"]["linkedin"]["image_path"])
    r = browser.post(f"/api/posts/{eid}/edit-image", json={"instruction": "Change the background to blue"}, headers=CSRF)
    assert r.status_code == 200, r.text
    new = r.json()
    assert images.edits and all("Change the background to blue" in i for i, _ in images.edits)
    assert {size for _, size in images.edits} == {"1088x1360", "1600x896"}  # one edit per distinct format
    _assert_sizes(settings, new, {"linkedin": (1080, 1350), "twitter": (1600, 900)})
    assert _bytes(settings, new["pending_payloads"]["linkedin"]["image_path"]) != before
    assert new["image_versions"][-1]["label"].startswith("Edited: Change the background")
    original = new["image_versions"][0]
    back = browser.post(f"/api/posts/{eid}/image-versions/{original['id']}/restore", headers=CSRF)
    assert back.status_code == 200, back.text
    assert _bytes(settings, back.json()["pending_payloads"]["linkedin"]["image_path"]) == before
    assert back.json()["image_version_id"] == original["id"]
    assert browser.post(f"/api/posts/{eid}/edit-image", json={"instruction": "x"}, headers=CSRF).status_code == 422


def test_edit_image_says_so_when_the_model_cannot_edit(tmp_path):
    client, _ = _studio(tmp_path, NoEditImages())
    with client as c:
        browser = signup(c, "noedit@example.com")
        record = _create(browser, platforms=("linkedin",))
        r = browser.post(f"/api/posts/{record['execution_id']}/edit-image", json={"instruction": "make it blue"}, headers=CSRF)
        assert r.status_code == 501 and "can edit pictures" in r.text
        assert browser.get("/api/posts/image-formats").json()["edit_supported"] is False
        unchanged = browser.get(f"/api/posts/{record['execution_id']}").json()
        assert unchanged["image_path"] == record["image_path"]  # the preview is untouched


def test_uploaded_picture_is_cropped_to_each_format(studio):
    client, settings = studio
    browser = signup(client, "upload@example.com")
    record = _create(browser, platforms=("linkedin", "twitter"), formats={"twitter": "square"})
    eid = record["execution_id"]
    r = browser.post(f"/api/posts/{eid}/image", files={"image": ("mine.png", _png(1600, 900), "image/png")}, headers=CSRF)
    assert r.status_code == 200, r.text
    assert r.json()["image_status"] == "UPLOADED_REUSED"
    _assert_sizes(settings, r.json(), {"linkedin": (1080, 1350), "twitter": (1080, 1080)})
    bad = browser.post(f"/api/posts/{eid}/image", files={"image": ("x.png", b"not an image", "image/png")}, headers=CSRF)
    assert bad.status_code == 422


# ------------------------------------------------------------------ edit / regenerate content
def test_regenerate_content_keeps_the_picture_and_every_version(studio):
    client, settings = studio
    browser = signup(client, "text@example.com")
    record = _create(browser, platforms=("linkedin", "instagram"))
    eid = record["execution_id"]
    r = browser.post(f"/api/posts/{eid}/regenerate-content", json={"suggestion": "Make it about saving time"}, headers=CSRF)
    assert r.status_code == 200, r.text
    new = r.json()
    assert new["generated_content"] != record["generated_content"]
    assert new["pending_payloads"]["linkedin"]["text"] != record["pending_payloads"]["linkedin"]["text"]
    for platform in ("linkedin", "instagram"):  # same pictures as before (the file may be a fresh re-encode)
        assert _bytes(settings, new["pending_payloads"][platform]["image_path"]) == \
            _bytes(settings, record["pending_payloads"][platform]["image_path"])
    assert [v["label"] for v in new["content_versions"]] == ["Original", "Regenerated"]
    again = browser.post(f"/api/posts/{eid}/regenerate-content", json={}, headers=CSRF).json()
    assert len(again["content_versions"]) == 3


def test_edit_content_with_ai_needs_an_instruction_and_is_a_new_version(studio):
    client, _ = studio
    browser = signup(client, "aiedit@example.com")
    record = _create(browser, platforms=("linkedin",))
    eid = record["execution_id"]
    assert browser.post(f"/api/posts/{eid}/edit-content", json={"instruction": ""}, headers=CSRF).status_code == 422
    r = browser.post(f"/api/posts/{eid}/edit-content", json={"instruction": "Make it shorter"}, headers=CSRF)
    assert r.status_code == 200, r.text
    assert r.json()["content_versions"][-1]["label"] == "Edited with AI"


def test_save_content_title_caption_hashtags_and_cta_then_revert(studio):
    client, _ = studio
    browser = signup(client, "own@example.com")
    record = _create(browser, platforms=("linkedin", "twitter"))
    eid = record["execution_id"]
    original_text = record["pending_payloads"]["linkedin"]["text"]
    body = {"platform": "linkedin", "caption": "My own words.", "hashtags": ["#Saving", "time"],
            "title": "A better title", "call_to_action": "Book a demo"}
    r = browser.put(f"/api/posts/{eid}/content", json=body, headers=CSRF)
    assert r.status_code == 200, r.text
    new = r.json()
    assert new["pending_payloads"]["linkedin"]["text"] == "My own words.\n\nBook a demo\n\n#Saving #time"
    assert new["content_headline"] == "A better title"
    assert new["pending_payloads"]["twitter"]["text"] == record["pending_payloads"]["twitter"]["text"]  # untouched
    original = new["content_versions"][0]
    back = browser.post(f"/api/posts/{eid}/content-versions/{original['id']}/restore", headers=CSRF).json()
    assert back["pending_payloads"]["linkedin"]["text"] == original_text
    assert back["content_headline"] == record["content_headline"]
    too_long = browser.put(f"/api/posts/{eid}/content", json={"platform": "twitter", "caption": "word " * 200}, headers=CSRF)
    assert too_long.status_code == 409 and "characters" in too_long.text
    absent = browser.put(f"/api/posts/{eid}/content", json={"platform": "instagram", "caption": "hi"}, headers=CSRF)
    assert absent.status_code == 409


def test_edit_text_still_works(studio):
    client, _ = studio
    browser = signup(client, "plain@example.com")
    record = _create(browser, platforms=("linkedin",))
    r = browser.put(f"/api/posts/{record['execution_id']}/text", json={"platform": "linkedin", "text": "Plain words"}, headers=CSRF)
    assert r.status_code == 200 and r.json()["pending_payloads"]["linkedin"]["text"] == "Plain words"


def test_a_published_post_can_no_longer_be_changed(studio):
    client, _ = studio
    browser = signup(client, "late@example.com")
    record = _create(browser, platforms=("linkedin",))
    eid = record["execution_id"]
    assert browser.post(f"/api/posts/{eid}/approve", headers=CSRF).status_code == 200
    for path, body in (("regenerate-content", {}), ("regenerate-image", {}), ("edit-image", {"instruction": "make it blue"}),
                       ("edit-content", {"instruction": "shorter"})):
        assert browser.post(f"/api/posts/{eid}/{path}", json=body, headers=CSRF).status_code == 409, path
    assert browser.put(f"/api/posts/{eid}/content", json={"platform": "linkedin", "caption": "late"}, headers=CSRF).status_code == 409


def test_earlier_pictures_can_be_previewed_only_by_their_owner(studio):
    client, settings = studio
    owner, other = signup(client, "owner-media@example.com"), signup(client, "other-media@example.com")
    record = _create(owner, platforms=("linkedin",))
    eid = record["execution_id"]
    new = owner.post(f"/api/posts/{eid}/regenerate-image", json={}, headers=CSRF).json()
    original = new["image_versions"][0]
    for path in (original["path"], original["variants"]["linkedin"]):  # the thumbnails of the Image versions strip
        name = path.replace("\\", "/").rsplit("/", 1)[-1]
        assert owner.get(f"/api/media/generated_images/{name}").status_code == 200
        assert other.get(f"/api/media/generated_images/{name}").status_code == 404
