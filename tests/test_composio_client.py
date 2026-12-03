"""Steps 3 and 6 at the Composio layer: per-user ids, never guessing a user, the concurrency cap,
429 retries, tolerant disconnect and per-user account caches. A fake SDK stands in for Composio."""
import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

from app.auth.context import NoUserContextError, UserContext, as_user
from app.integrations.composio_client import AccountResolver, ComposioClient
from conftest import make_settings

ALICE = UserContext(user_id="usr_alice", composio_user_id="u_alice")
BOB = UserContext(user_id="usr_bob", composio_user_id="u_bob")


class HttpError(Exception):
    def __init__(self, status, headers=None):
        super().__init__(f"HTTP {status}")
        self.status_code = status
        self.response = SimpleNamespace(status_code=status, headers=headers or {})


class FakeAccounts:
    def __init__(self):
        self.by_user = {"u_alice": [SimpleNamespace(id="ca_alice", status="ACTIVE", is_disabled=False, created_at="1")],
                        "u_bob": [SimpleNamespace(id="ca_bob", status="ACTIVE", is_disabled=False, created_at="1")]}
        self.list_calls = []
        self.deleted = []
        self.missing = set()

    def list(self, user_ids, toolkit_slugs):
        self.list_calls.append(user_ids[0])
        return SimpleNamespace(items=list(self.by_user.get(user_ids[0], [])))

    def delete(self, account_id, revoke_on_delete=True):
        if account_id in self.missing:
            raise HttpError(404)
        self.deleted.append(account_id)

    def link(self, user_id, auth_config, callback_url=None, allow_multiple=False):
        return SimpleNamespace(redirect_url=f"https://connect.example/{user_id}/{auth_config}")


class FakeAuthConfigs:
    def list(self, toolkit_slug):
        return SimpleNamespace(items=[SimpleNamespace(id=f"ac_{toolkit_slug}", created_at="1")])


def make_client(tmp_path, **overrides) -> tuple[ComposioClient, FakeAccounts]:
    client = ComposioClient(make_settings(tmp_path, composio_api_key="test-key", **overrides))
    accounts = FakeAccounts()
    client._sdk = SimpleNamespace(connected_accounts=accounts, auth_configs=FakeAuthConfigs())
    return client, accounts


def test_no_user_means_no_composio_call(tmp_path):
    client, accounts = make_client(tmp_path)
    with pytest.raises(NoUserContextError):
        asyncio.run(client.lookup_account("linkedin"))
    assert accounts.list_calls == []


def test_each_user_uses_their_own_composio_id(tmp_path):
    client, accounts = make_client(tmp_path)

    async def scenario():
        with as_user(ALICE):
            a = await client.lookup_account("linkedin")
            link = await client.create_connect_link("linkedin")
        with as_user(BOB):
            b = await client.lookup_account("linkedin")
        return a, b, link

    a, b, link = asyncio.run(scenario())
    assert (a.account_id, b.account_id) == ("ca_alice", "ca_bob")
    assert accounts.list_calls == ["u_alice", "u_bob"]
    assert link == "https://connect.example/u_alice/ac_linkedin"


def test_disconnect_only_touches_that_user_and_tolerates_already_deleted(tmp_path):
    client, accounts = make_client(tmp_path)
    accounts.by_user["u_alice"].append(SimpleNamespace(id="ca_alice_old", status="EXPIRED", is_disabled=False, created_at="0"))
    accounts.missing.add("ca_alice_old")  # deleted by an earlier click

    async def scenario():
        with as_user(ALICE):
            return await client.disconnect("linkedin")

    assert asyncio.run(scenario()) == 1
    assert accounts.deleted == ["ca_alice"]


def test_rate_limited_calls_wait_and_retry(tmp_path):
    client, _ = make_client(tmp_path)
    attempts = {"n": 0}

    def flaky():
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise HttpError(429, {"Retry-After": "0"})
        return "ok"

    started = time.monotonic()
    assert asyncio.run(client._call(flaky)) == "ok"
    assert attempts["n"] == 3
    assert time.monotonic() - started >= 1.0  # waited (0.5 s minimum) twice

    def always_429():
        raise HttpError(429, {"Retry-After": "0"})

    with pytest.raises(HttpError):
        asyncio.run(client._call(always_429))


def test_other_errors_are_not_retried(tmp_path):
    client, _ = make_client(tmp_path)
    attempts = {"n": 0}

    def broken():
        attempts["n"] += 1
        raise HttpError(500)

    with pytest.raises(HttpError):
        asyncio.run(client._call(broken))
    assert attempts["n"] == 1


def test_concurrency_is_capped_across_users(tmp_path):
    client, _ = make_client(tmp_path, composio_max_concurrency=2)
    lock = threading.Lock()
    state = {"now": 0, "max": 0}

    def slow():
        with lock:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
        time.sleep(0.05)
        with lock:
            state["now"] -= 1

    async def scenario():
        await asyncio.gather(*(client._call(slow) for _ in range(8)))

    asyncio.run(scenario())
    assert state["max"] == 2


def test_account_cache_is_per_user_and_pin_is_owner_only(tmp_path):
    client, accounts = make_client(tmp_path)
    resolver = AccountResolver(client, "linkedin", pinned_id="ca_pinned")
    owner = UserContext(user_id="owner", composio_user_id="u_alice")
    accounts.by_user["u_alice"].append(SimpleNamespace(id="ca_pinned", status="ACTIVE", is_disabled=False, created_at="0"))

    async def scenario():
        with as_user(ALICE):
            a1 = await resolver.get()
            a2 = await resolver.get()  # cached
        with as_user(BOB):
            b = await resolver.get()
        with as_user(owner):
            o = await resolver.get()
        return a1, a2, b, o

    a1, a2, b, o = asyncio.run(scenario())
    assert (a1.account_id, a2.account_id, b.account_id) == ("ca_alice", "ca_alice", "ca_bob")
    assert accounts.list_calls.count("u_alice") == 2  # alice once (then cached), owner once
    assert o.account_id == "ca_pinned"  # the .env pin applies to the owner...
    assert a1.account_id != "ca_pinned"  # ...never to anyone else
