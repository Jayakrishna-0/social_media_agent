"""Image providers: OpenAI and Gemini, the provider switching in the studio, and posts saved with removed providers.

IMPORTANT: these are CONTRACT tests. The provider classes make real HTTP requests, but to a small local server that
answers the way each provider's documentation says. They prove the request shape, response handling and error mapping
in our code. They are NOT proof that the live providers accept these requests: that needs a real API key (see the
`live` tests at the bottom, which only run when a key is present in the environment).
"""
import asyncio
import base64
import io
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from PIL import Image

from app.tools.image_providers import (
    GeminiImageProvider, ImageProviderNotConfigured, ImageProviderRegistry,
)
from app.tools.image_tools import ImageEditUnsupported, ImageProvider
from app.utils.image_models import CATALOG, ImageChoiceError, closest_ratio, normalize_selection
from app.utils.retry_handler import AuthError, PermanentError, TransientError
from conftest import CSRF, make_settings, signup
from test_revise import FakeImages, _bytes, _create, _png, _studio, images, studio  # noqa: F401 (fixtures)


def png(width=64, height=80, color=(10, 120, 200)):
    return _png(width, height, color)


class Server:
    """A local HTTP server: records every request and answers from `routes` ((method, path) -> (status, headers, body) or a callable)."""

    def __init__(self):
        self.requests: list[dict] = []
        self.routes: dict = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _serve(self):
                body = self.rfile.read(int(self.headers.get("content-length") or 0))
                path = self.path.split("?")[0]
                outer.requests.append({"method": self.command, "path": path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
                route = outer.routes.get((self.command, path))
                result = route() if callable(route) else route
                status, headers, payload = result if result else (404, {}, b"{}")
                if isinstance(payload, (dict, list)):
                    payload, headers = json.dumps(payload).encode(), {"content-type": "application/json", **headers}
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("content-length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = do_POST = _serve

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()

    def json_body(self, index=-1):
        return json.loads(self.requests[index]["body"])


@pytest.fixture
def server():
    s = Server()
    yield s
    s.close()


def run(coro):
    return asyncio.run(coro)


def decode(data: bytes):
    return Image.open(io.BytesIO(data))


# ------------------------------------------------------------------ ratios
def test_closest_ratio_picks_the_nearest_shape():
    assert closest_ratio("1088x1360", ["1:1", "4:5", "16:9"]) == "4:5"
    assert closest_ratio("1600x896", ["1:1", "4:5", "16:9"]) == "16:9"
    assert closest_ratio("1088x1936", ["1:1", "2:3", "9:16"]) == "9:16"


def test_the_catalogue_knows_every_provider_and_who_can_edit():
    assert set(CATALOG) == {"openai", "gemini"}  # FLUX and Stability were removed
    assert normalize_selection(None, None) == (None, None)
    assert normalize_selection("Gemini", None) == ("gemini", "gemini-nano-banana-2.1")
    assert CATALOG["openai"].default_model == "gpt-image-2"  # the existing default is kept
    with pytest.raises(ImageChoiceError):
        normalize_selection("midjourney", None)
    with pytest.raises(ImageChoiceError):
        normalize_selection("gemini", "gpt-image-2")
    with pytest.raises(ImageChoiceError):
        normalize_selection(None, "gpt-image-2")


# ------------------------------------------------------------------ Gemini
def gemini(server, model="gemini-nano-banana-2.1"):
    return GeminiImageProvider("test-key", model, server.url, timeout=5)


def test_gemini_generate_sends_prompt_ratio_and_key_and_reads_the_image(server):
    server.routes[("POST", "/v1beta/interactions")] = (200, {}, {"output_image": {"data": base64.b64encode(png()).decode()}})
    data = run(gemini(server).generate_image("a red bike", "1088x1360"))
    assert decode(data).size == (64, 80)
    req = server.requests[0]
    assert req["headers"]["x-goog-api-key"] == "test-key"
    assert server.json_body() == {"model": "gemini-nano-banana-2.1", "input": "a red bike",
                                  "response_format": {"type": "image", "aspect_ratio": "4:5"}}


def test_gemini_edit_sends_the_picture_with_the_instruction(server):
    block = {"type": "image", "data": base64.b64encode(png(8, 8)).decode()}
    server.routes[("POST", "/v1beta/interactions")] = (200, {}, {"steps": [{"type": "model_output", "content": [block]}]})
    source = png()
    out = run(gemini(server).edit_image(source, "make it blue", "1600x896"))
    assert decode(out).size == (8, 8)
    body = server.json_body()
    assert body["input"][0] == {"type": "text", "text": "make it blue"}
    assert body["input"][1]["type"] == "image" and base64.b64decode(body["input"][1]["data"]) == source
    assert body["response_format"]["aspect_ratio"] == "16:9"


def test_gemini_ratio_lists_differ_by_model():
    assert "8:1" in GeminiImageProvider.ratios_for("gemini-nano-banana-2.1")
    assert "8:1" not in GeminiImageProvider.ratios_for("gemini-3-pro-image")
    assert "8:1" not in GeminiImageProvider.ratios_for("gemini-2.5-flash-image")


@pytest.mark.parametrize("status,body,error", [
    (401, {"error": {"message": "bad key"}}, AuthError),
    (400, {"error": {"message": "API key not valid. Please pass a valid API key."}}, AuthError),
    (403, {"error": {"message": "permission denied"}}, AuthError),
    (429, {"error": {"message": "quota"}}, TransientError),
    (503, {"error": {"message": "overloaded"}}, TransientError),
    (402, {"error": {"message": "billing"}}, PermanentError),
    (400, {"error": {"message": "unsupported aspect ratio"}}, PermanentError),
])
def test_gemini_errors_are_mapped_and_name_the_provider(server, status, body, error):
    server.routes[("POST", "/v1beta/interactions")] = (status, {}, body)
    with pytest.raises(error) as exc:
        run(gemini(server).generate_image("x", "1024x1024"))
    assert "Google Gemini" in str(exc.value) and "test-key" not in str(exc.value)


def test_gemini_text_only_answer_is_an_error_not_an_image(server):
    server.routes[("POST", "/v1beta/interactions")] = (200, {}, {"output_text": "I cannot draw that"})
    with pytest.raises(PermanentError, match="no image came back"):
        run(gemini(server).generate_image("x", "1024x1024"))


def test_gemini_timeout_is_transient(server):
    import time
    server.routes[("POST", "/v1beta/interactions")] = lambda: (time.sleep(0.6), (200, {}, {}))[1]
    provider = GeminiImageProvider("k", "gemini-nano-banana-2.1", server.url, timeout=0.2)
    with pytest.raises(TransientError, match="timed out"):
        run(provider.generate_image("x", "1024x1024"))


# ------------------------------------------------------------------ registry
def test_registry_describes_providers_without_exposing_keys(tmp_path):
    settings = make_settings(tmp_path, gemini_api_key="gem-secret-123", image_text_check=False)
    registry = ImageProviderRegistry(settings)
    info = registry.describe()
    assert {p["id"] for p in info["providers"]} == {"openai", "gemini"}
    gem = next(p for p in info["providers"] if p["id"] == "gemini")
    assert gem["configured"] is True and gem["key_setting"] == "GEMINI_API_KEY"
    assert next(p for p in info["providers"] if p["id"] == "openai")["configured"] is False
    assert "gem-secret-123" not in json.dumps(info)
    assert all(m["edit"] for p in info["providers"] for m in p["models"])  # every offered model can edit
    with pytest.raises(ImageProviderNotConfigured, match="OPENAI_API_KEY"):
        registry.resolve("openai", "gpt-image-2")


def test_registry_builds_the_right_class_and_keeps_the_default(tmp_path):
    settings = make_settings(tmp_path, gemini_api_key="g", openai_api_key="o", image_text_check=False)
    default = FakeImages()
    registry = ImageProviderRegistry(settings, default=default)
    assert registry.resolve(None, None) is default  # nothing chosen: the server default
    assert isinstance(registry.resolve("gemini", None), GeminiImageProvider)
    assert registry.resolve("openai", "gpt-image-1-mini").model == "gpt-image-1-mini"
    assert registry.resolve("gemini", "gemini-3-pro-image").model == "gemini-3-pro-image"


def test_server_default_is_still_openai_gpt_image_2(tmp_path):
    settings = make_settings(tmp_path, openai_api_key="sk-test", image_text_check=False)
    assert settings.image_provider == "openai" and settings.image_model is None
    default = ImageProviderRegistry(settings).configured_default()
    assert default.name == "openai" and default.model == "gpt-image-2" and default.supports_image_editing()
    assert "4:5" in default.supported_aspect_ratios()


def test_every_provider_exposes_the_common_interface(tmp_path):
    settings = make_settings(tmp_path, openai_api_key="o", gemini_api_key="g", image_text_check=False)
    registry = ImageProviderRegistry(settings)
    for pid, spec in CATALOG.items():
        for model in spec.models:
            p = registry.build(pid, model.id)
            assert isinstance(p, ImageProvider)
            assert p.supports_image_editing() is model.edit, (pid, model.id)
            assert p.supported_aspect_ratios(), (pid, model.id)
            assert callable(p.generate_image) and callable(p.edit_image)


# ------------------------------------------------------------------ in the studio: selection, switching, history, errors
class Named(FakeImages):
    def __init__(self, name, model, edit=True):
        super().__init__()
        self.name, self.model, self.supports_edit = name, model, edit

    async def edit(self, image, instruction, size=None):
        if not self.supports_edit:
            raise ImageEditUnsupported("never reached")
        return await super().edit(image, instruction, size)


class Broken(Named):
    def __init__(self, name, model, error):
        super().__init__(name, model)
        self.error = error

    async def generate(self, prompt, size=None):
        raise self.error

    async def edit(self, image, instruction, size=None):
        raise self.error


@pytest.fixture
def switching(tmp_path):
    from app.dependencies import build_container
    from app.main import create_app
    from conftest import FakeMailer, fake_runner
    from fastapi.testclient import TestClient

    settings = make_settings(tmp_path, image_text_check=False)
    default = FakeImages()
    container = build_container(settings, runner=fake_runner, image_provider=default, video_generator=None, mailer=FakeMailer())
    registry = container.orchestrator.image_generator.providers
    fakes = {"gemini": Named("gemini", "gemini-nano-banana-2.1"), "openai": Named("openai", "gpt-image-1-mini", edit=False)}  # an OpenAI model that cannot edit
    registry.overrides.update(fakes)
    with TestClient(create_app(settings, container)) as client:
        yield client, settings, default, fakes, registry


def post_json(browser, path, body):
    return browser.post(path, json=body, headers=CSRF)


def test_a_post_can_choose_its_image_model_and_the_choice_is_saved_and_labelled(switching):
    client, settings, default, fakes, _ = switching
    browser = signup(client, "choose@example.com")
    r = browser.post("/api/posts/create", data={"topic": "Team productivity", "platforms": ["linkedin"], "review": "true",
                     "preferences": json.dumps({"image_mode": "generate", "image_style": "illustration",
                                                "image_provider": "gemini"})}, headers=CSRF)
    assert r.status_code == 200, r.text
    record = browser.get(f"/api/posts/{r.json()['execution_id']}").json()
    assert fakes["gemini"].calls and not default.calls  # drawn by the chosen provider only
    assert record["image_provider"] == "gemini" and record["image_model"] == "gemini-nano-banana-2.1"
    assert record["preferences"]["image_provider"] == "gemini"


def test_posts_without_a_choice_use_the_server_default(switching):
    client, settings, default, fakes, _ = switching
    record = _create(signup(client, "default@example.com"), platforms=("linkedin",))
    assert default.calls and record["image_provider"] == "fake"
    assert record["preferences"]["image_provider"] is None


def test_unknown_provider_is_rejected_before_any_work(switching):
    client, *_ = switching
    browser = signup(client, "unknown@example.com")
    r = browser.post("/api/posts/create", data={"topic": "x", "platforms": ["linkedin"],
                     "preferences": json.dumps({"image_provider": "midjourney"})}, headers=CSRF)
    assert r.status_code == 422 and "Unknown image provider" in r.text


def test_switching_provider_on_regenerate_edit_and_history(switching):
    client, settings, default, fakes, _ = switching
    browser = signup(client, "switch@example.com")
    record = _create(browser, platforms=("linkedin",))
    eid = record["execution_id"]
    # regenerate with another provider: the post now uses it, the history says who drew each picture
    regen = post_json(browser, f"/api/posts/{eid}/regenerate-image", {"provider": "gemini"})
    assert regen.status_code == 200, regen.text
    new = regen.json()
    assert fakes["gemini"].calls and new["image_provider"] == "gemini" and new["preferences"]["image_provider"] == "gemini"
    assert [(v["label"], v["provider"]) for v in new["image_versions"]] == [("Original", "fake"), ("Regenerated", "gemini")]
    # later actions keep using the saved choice
    edit = post_json(browser, f"/api/posts/{eid}/edit-image", {"instruction": "make it blue"})
    assert edit.status_code == 200 and fakes["gemini"].edits and not default.edits
    assert edit.json()["image_versions"][-1]["provider"] == "gemini"
    # restore the original: its picture comes back and the history still names its provider
    original = new["image_versions"][0]
    back = browser.post(f"/api/posts/{eid}/image-versions/{original['id']}/restore", headers=CSRF).json()
    assert back["image_provider"] == "fake" and back["image_version_id"] == original["id"]
    assert _bytes(settings, back["image_path"]) == _bytes(settings, record["image_path"])


def test_editing_with_a_provider_that_cannot_edit_is_refused_clearly_and_nothing_changes(switching):
    client, settings, default, fakes, _ = switching
    browser = signup(client, "noedit-switch@example.com")
    eid = _create(browser, platforms=("linkedin",))["execution_id"]
    before = browser.get(f"/api/posts/{eid}").json()
    r = post_json(browser, f"/api/posts/{eid}/edit-image", {"instruction": "make it blue", "provider": "openai"})
    assert r.status_code == 501
    assert "openai" in r.text and "cannot edit pictures" in r.text and "Regenerate image" in r.text
    assert not fakes["openai"].calls and not fakes["openai"].edits  # no silent regeneration
    after = browser.get(f"/api/posts/{eid}").json()
    assert after["image_path"] == before["image_path"] and len(after["image_versions"]) == len(before["image_versions"])
    assert after["preferences"]["image_provider"] is None  # the failed try did not change the post's model
    # the user can still regenerate with it (an explicit new picture) or edit with a provider that can
    assert post_json(browser, f"/api/posts/{eid}/regenerate-image", {"provider": "openai"}).status_code == 200
    assert fakes["openai"].calls


def test_a_provider_without_a_key_is_an_error_not_a_silent_switch(switching):
    client, _s, _d, _f, registry = switching
    browser = signup(client, "nokey@example.com")
    eid = _create(browser, platforms=("linkedin",))["execution_id"]
    before = browser.get(f"/api/posts/{eid}").json()
    registry.overrides.pop("openai")  # this server has no OpenAI key
    r = post_json(browser, f"/api/posts/{eid}/regenerate-image", {"provider": "openai"})
    assert r.status_code == 409 and "OpenAI" in r.text and "OPENAI_API_KEY" in r.text
    r = post_json(browser, f"/api/posts/{eid}/edit-image", {"instruction": "make it blue", "provider": "openai"})
    assert r.status_code == 409 and "OPENAI_API_KEY" in r.text
    after = browser.get(f"/api/posts/{eid}").json()
    assert after["image_path"] == before["image_path"] and after["preferences"]["image_provider"] is None
    assert post_json(browser, f"/api/posts/{eid}/regenerate-image", {"provider": "midjourney"}).status_code == 422


@pytest.mark.parametrize("error,status,words", [
    (AuthError("Google Gemini: the API key was rejected"), 409, "API key was rejected"),
    (PermanentError("Google Gemini: the account is out of credits."), 409, "out of credits"),
])
def test_provider_failures_name_the_provider_and_keep_the_picture(tmp_path, error, status, words):
    from app.dependencies import build_container
    from app.main import create_app
    from conftest import FakeMailer, fake_runner
    from fastapi.testclient import TestClient

    settings = make_settings(tmp_path, image_text_check=False)
    container = build_container(settings, runner=fake_runner, image_provider=FakeImages(), video_generator=None, mailer=FakeMailer())
    container.orchestrator.image_generator.providers.overrides["gemini"] = Broken("gemini", "gemini-nano-banana-2.1", error)
    with TestClient(create_app(settings, container)) as client:
        browser = signup(client, "fail@example.com")
        record = _create(browser, platforms=("linkedin",))
        eid = record["execution_id"]
        r = post_json(browser, f"/api/posts/{eid}/regenerate-image", {"provider": "gemini"})
        assert r.status_code == status and "Google Gemini" in r.text and words in r.text
        r = post_json(browser, f"/api/posts/{eid}/edit-image", {"instruction": "make it blue", "provider": "gemini"})
        assert r.status_code == status and "Google Gemini" in r.text
        after = browser.get(f"/api/posts/{eid}").json()
        assert after["image_path"] == record["image_path"] and after["preferences"]["image_provider"] is None
        # the user switches to another provider and it works
        assert post_json(browser, f"/api/posts/{eid}/regenerate-image", {"provider": None}).status_code == 200


def test_image_providers_endpoint_lists_models_ratios_and_edit_support(switching):
    client, *_ = switching
    browser = signup(client, "catalog@example.com")
    info = browser.get("/api/posts/image-providers").json()
    ids = [p["id"] for p in info["providers"]]
    assert ids[:2] == ["openai", "gemini"] and not {"bfl", "stability"} & set(ids)
    assert info["default"]["provider"] == "fake"
    gem = next(p for p in info["providers"] if p["id"] == "gemini")
    assert gem["configured"] is True and gem["models"][0]["edit"] is True and "16:9" in gem["models"][0]["aspect_ratios"]
    assert "flux" not in json.dumps(info).lower() and "stability" not in json.dumps(info).lower()
    assert "secret" not in json.dumps(info).lower()


# ------------------------------------------------------------------ posts saved with the removed FLUX / Stability providers
def _rewrite_history(settings, eid, change):
    from app.storage.base_storage import Collection
    path = settings.data_dir / f"{Collection.HISTORY.value}.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    items = doc["items"] if isinstance(doc.get("items"), dict) else doc
    change(items[eid])
    path.write_text(json.dumps(doc), encoding="utf-8")


@pytest.mark.parametrize("provider,model", [("bfl", "flux-2-pro"), ("stability", "stable-image-core")])
def test_a_post_saved_with_a_removed_provider_still_works_and_keeps_its_pictures(studio, provider, model):
    client, settings = studio
    browser = signup(client, f"legacy-{provider}@example.com")
    record = _create(browser, platforms=("linkedin",))
    eid = record["execution_id"]
    browser.post(f"/api/posts/{eid}/regenerate-image", json={}, headers=CSRF)  # two pictures in the history

    def old(r):
        r["preferences"]["image_provider"], r["preferences"]["image_model"] = provider, model
        r["image_provider"], r["image_model"] = provider, model
        for v in r["image_versions"]:
            v["provider"], v["model"] = provider, model

    _rewrite_history(settings, eid, old)
    got = browser.get(f"/api/posts/{eid}")
    assert got.status_code == 200, got.text
    post = got.json()
    assert post["preferences"]["image_provider"] is None  # it uses the server default from now on
    assert post["image_provider"] == provider  # the history still says who drew the old pictures
    assert [v["provider"] for v in post["image_versions"]] == [provider, provider]
    assert browser.get("/api/media/generated_images/" + post["image_path"].replace("\\", "/").rsplit("/", 1)[-1]).status_code == 200  # the old picture is still served
    assert any(p["execution_id"] == eid for p in (browser.get("/api/posts").json().get("items") or browser.get("/api/posts").json()))
    # every workflow keeps working: regenerate, edit, restore
    assert browser.post(f"/api/posts/{eid}/regenerate-image", json={}, headers=CSRF).status_code == 200
    assert browser.post(f"/api/posts/{eid}/edit-image", json={"instruction": "make it blue"}, headers=CSRF).status_code == 200
    original = browser.get(f"/api/posts/{eid}").json()["image_versions"][0]
    back = browser.post(f"/api/posts/{eid}/image-versions/{original['id']}/restore", headers=CSRF)
    assert back.status_code == 200 and back.json()["image_provider"] == provider
    assert len(back.json()["image_versions"]) >= 4  # nothing was deleted


@pytest.mark.parametrize("provider", ["bfl", "stability", "BFL"])
def test_new_requests_cannot_choose_a_removed_provider(studio, provider):
    client, _ = studio
    browser = signup(client, f"removed-{provider}@example.com")
    r = browser.post("/api/posts/create", data={"topic": "x", "platforms": ["linkedin"],
                     "preferences": json.dumps({"image_provider": provider})}, headers=CSRF)
    assert r.status_code == 422 and "no longer available" in r.text
    eid = _create(browser, platforms=("linkedin",))["execution_id"]
    assert browser.post(f"/api/posts/{eid}/regenerate-image", json={"provider": provider}, headers=CSRF).status_code == 422
    assert browser.post(f"/api/posts/{eid}/edit-image", json={"instruction": "make it blue", "provider": provider}, headers=CSRF).status_code == 422


def test_server_settings_naming_a_removed_provider_fall_back_to_the_default(monkeypatch):
    from app.config import Settings
    for value in ("bfl", "stability", "BFL"):
        monkeypatch.setenv("IMAGE_PROVIDER", value)
        assert Settings(_env_file=None).image_provider == "openai"


# ------------------------------------------------------------------ live (real API) tests: only with a key in the environment
LIVE = [
    ("gemini", "GEMINI_API_KEY", "gemini-nano-banana-2.1", True),
    ("openai", "OPENAI_API_KEY", "gpt-image-2", True),
]


@pytest.mark.parametrize("provider,env,model,edits", LIVE, ids=[x[0] for x in LIVE])
def test_live_provider_generates_and_edits(tmp_path, provider, env, model, edits):
    """Real API call (costs credits). Skipped unless the key is set in the process environment."""
    key = os.environ.get(env)
    if not key or os.environ.get("RUN_LIVE_IMAGE_TESTS") != "1":
        pytest.skip(f"set {env} and RUN_LIVE_IMAGE_TESTS=1 to call the real {provider} API")
    settings = make_settings(tmp_path, **{env.lower(): key}, image_text_check=False)
    p = ImageProviderRegistry(settings).build(provider, model)
    data = run(p.generate_image("A simple flat illustration of a blue bicycle on a white background", "1024x1024"))
    assert decode(data).size[0] > 256
    if edits:
        out = run(p.edit_image(data, "Make the bicycle red", "1024x1024"))
        assert decode(out).size[0] > 256
    else:
        with pytest.raises(ImageEditUnsupported):
            run(p.edit_image(data, "Make the bicycle red", "1024x1024"))
