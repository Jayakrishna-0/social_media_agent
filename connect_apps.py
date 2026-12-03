"""Connect LinkedIn / WhatsApp / Instagram / X accounts to Composio (run once, outside the API).

Usage:
    python connect_apps.py                     # connect every app
    python connect_apps.py instagram twitter   # connect some apps
    python connect_apps.py linkedin            # connect one app
    python connect_apps.py --list              # show existing connections
    python connect_apps.py whatsapp --force    # add a new connection even if one is active
    python connect_apps.py --save-only         # just write the current connection ids into .env
    python connect_apps.py linkedin --user a@b.com   # connect for one logged-in user of the web app

Without --user the script acts for the owner account (COMPOSIO_USER_ID), the one the API key logs in as.

For each app the script opens the authorization link in your browser and waits until you approve
it. When an app is connected, its <APP>_CONNECTED_ACCOUNT_ID and <APP>_AUTH_CONFIG_ID are written
into .env (a backup is kept in .env.bak). Pass --no-save to leave .env untouched.

X (twitter) has no Composio-managed login. Put your X developer app's OAuth 2.0 credentials in
.env as TWITTER_CLIENT_ID / TWITTER_CLIENT_SECRET and the script creates the Composio auth config
for you (its callback URL must be registered in the X app first; see the printed instructions).

Requires COMPOSIO_API_KEY in .env.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import webbrowser
from typing import Any, Optional

from app.config import PROJECT_ROOT, Settings, get_settings
from app.integrations.composio_client import ComposioClient
from app.schemas.input_schema import Platform


# Composio has no managed OAuth for X: the auth config must hold your own X developer app credentials.
NO_MANAGED_AUTH = {Platform.TWITTER}
ENV_PATH = PROJECT_ROOT / ".env"
TWITTER_SCOPES = "tweet.read tweet.write users.read offline.access media.write"


# --- .env helpers ---------------------------------------------------------------------------------

def _env_line_key(line: str) -> Optional[str]:
    m = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
    return m.group(1) if m else None


def read_env_value(key: str) -> Optional[str]:
    """The value from the process environment, else from .env (quotes stripped)."""
    if os.environ.get(key):
        return os.environ[key]
    if not ENV_PATH.exists():
        return None
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        if _env_line_key(line) == key:
            value = line.split("=", 1)[1].strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            return value or None
    return None


def save_env(values: dict[str, str]) -> None:
    """Set each KEY=value in .env: replace the existing line in place, else append it. Keeps everything else."""
    values = {k: v for k, v in values.items() if v}
    if not values:
        return
    text = ENV_PATH.read_text(encoding="utf-8") if ENV_PATH.exists() else ""
    if ENV_PATH.exists():
        shutil.copy2(ENV_PATH, ENV_PATH.with_name(".env.bak"))
    lines = text.splitlines()
    pending = dict(values)
    changed: list[str] = []
    for i, line in enumerate(lines):
        key = _env_line_key(line)
        if key in pending:
            new_line = f"{key}={pending.pop(key)}"
            if line.strip() != new_line:
                changed.append(key)
            lines[i] = new_line
    if pending:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append("# Added by connect_apps.py")
        for key, value in pending.items():
            lines.append(f"{key}={value}")
            changed.append(key)
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if changed:
        print(f"  Saved to .env: {', '.join(f'{k}={values[k]}' for k in changed)}")
    else:
        print("  .env already up to date.")


def env_values(platform: Platform, account_id: Optional[str], auth_config_id: Optional[str]) -> dict[str, str]:
    prefix = platform.value.upper()
    return {f"{prefix}_CONNECTED_ACCOUNT_ID": account_id or "", f"{prefix}_AUTH_CONFIG_ID": auth_config_id or ""}


def composio_user_for(settings: Settings, email: str) -> Optional[str]:
    """Composio user id of a web-app account (data/users.json)."""
    import json

    path = settings.data_dir / "users.json"
    if not path.exists():
        return None
    items = json.loads(path.read_text(encoding="utf-8")).get("items", {})
    email = email.strip().lower()
    return next((u.get("composio_user_id") for u in items.values() if u.get("email") == email), None)


# --- Composio helpers -----------------------------------------------------------------------------

def auth_config_for(settings: Settings, platform: Platform) -> Optional[str]:
    return getattr(settings, f"{platform.value}_auth_config_id")


def list_accounts(sdk: Any, user_id: str, platform: Platform) -> list[Any]:
    page = sdk.connected_accounts.list(user_ids=[user_id], toolkit_slugs=[platform.value])
    return list(getattr(page, "items", []) or [])


def active_account(accounts: list[Any]) -> Optional[Any]:
    return next(
        (a for a in accounts if str(getattr(a, "status", "")).upper() == "ACTIVE" and not getattr(a, "is_disabled", False)),
        None,
    )


def auth_config_of(account: Any) -> Optional[str]:
    """The auth config id a connected account was made with (the SDK nests it as account.auth_config.id)."""
    nested = getattr(account, "auth_config", None)
    if nested is not None:
        found = getattr(nested, "id", None) or (nested.get("id") if isinstance(nested, dict) else None)
        if found:
            return found
    return getattr(account, "auth_config_id", None)


def create_twitter_auth_config(sdk: Any) -> str:
    client_id = read_env_value("TWITTER_CLIENT_ID")
    client_secret = read_env_value("TWITTER_CLIENT_SECRET")
    if not (client_id and client_secret):
        raise RuntimeError(
            "Composio has no managed login for X. Either create a Twitter auth config in the Composio "
            "dashboard and set TWITTER_AUTH_CONFIG_ID, or put your X app's OAuth 2.0 keys in .env as "
            "TWITTER_CLIENT_ID=... and TWITTER_CLIENT_SECRET=... and run this again."
        )
    created = sdk.auth_configs.create(
        Platform.TWITTER.value,
        {
            "type": "use_custom_auth",
            "auth_scheme": "OAUTH2",
            "credentials": {"client_id": client_id, "client_secret": client_secret, "scopes": TWITTER_SCOPES},
        },
    )
    print(f"  Created Twitter auth config {created.id} from TWITTER_CLIENT_ID / TWITTER_CLIENT_SECRET.")
    print("  Make sure the X app's Callback URI matches Composio's redirect URL (shown on this auth config in")
    print("  the Composio dashboard), and that App permissions are 'Read and write'.")
    return created.id


def resolve_auth_config(sdk: Any, settings: Settings, platform: Platform) -> str:
    """Configured auth config id, else the newest one for the toolkit, else a new one."""
    configured = auth_config_for(settings, platform)
    if configured:
        return configured
    existing = list(getattr(sdk.auth_configs.list(toolkit_slug=platform.value), "items", []) or [])
    if existing:
        newest = sorted(existing, key=lambda c: str(getattr(c, "created_at", "")), reverse=True)[0]
        print(f"  No {platform.value.upper()}_AUTH_CONFIG_ID set; using existing auth config {newest.id}.")
        return newest.id
    if platform in NO_MANAGED_AUTH:
        return create_twitter_auth_config(sdk)
    created = sdk.auth_configs.create(platform.value, {"type": "use_composio_managed_auth"})
    print(f"  No {platform.value.upper()}_AUTH_CONFIG_ID set; created Composio-managed auth config {created.id}.")
    return created.id


def start_connection(sdk: Any, settings: Settings, auth_config_id: str, callback_url: Optional[str], force: bool) -> Any:
    # connected_accounts.link is the supported flow (the legacy initiate endpoint is retired
    # for Composio-managed OAuth configs).
    return sdk.connected_accounts.link(
        settings.composio_user_id, auth_config_id, callback_url=callback_url, allow_multiple=force
    )


# --- Commands -------------------------------------------------------------------------------------

def connect(sdk: Any, settings: Settings, platform: Platform, args: argparse.Namespace) -> bool:
    print(f"\n== {platform.value} ==")
    try:
        values = _connect(sdk, settings, platform, args)
    except Exception as exc:  # Composio API errors: report and continue with the next app
        print(f"  Failed: {exc.__class__.__name__}: {exc}")
        return False
    if values is None:
        return False
    if values and not args.no_save:
        save_env(values)
    return True


def _connect(sdk: Any, settings: Settings, platform: Platform, args: argparse.Namespace) -> Optional[dict[str, str]]:
    """Returns the .env values to save ({} when there is nothing to save yet), or None on failure."""
    existing = active_account(list_accounts(sdk, settings.composio_user_id, platform))
    if existing and not args.force:
        print(f"  Already connected (account {existing.id}). Use --force to add another connection.")
        return env_values(platform, existing.id, auth_config_of(existing) or auth_config_for(settings, platform))

    auth_config_id = resolve_auth_config(sdk, settings, platform)
    request = start_connection(sdk, settings, auth_config_id, args.callback_url, args.force)
    redirect_url = getattr(request, "redirect_url", None)
    if not redirect_url:
        print(f"  Composio returned no authorization link (connection {getattr(request, 'id', '?')}, status {getattr(request, 'status', '?')}).")
        return None
    print("  Approve access in your browser:\n")
    print(f"  {redirect_url}\n")
    if not args.no_browser:
        try:
            webbrowser.open(redirect_url)
        except Exception:
            pass  # the link is printed above
    if args.no_wait:
        print("  Not waiting. Run `python connect_apps.py --save-only` after approving to save the ids.")
        return env_values(platform, None, auth_config_id)

    print(f"  Waiting up to {args.timeout}s for approval...")
    try:
        account = request.wait_for_connection(timeout=args.timeout)
    except Exception as exc:  # timeout or terminal state (FAILED/EXPIRED)
        print(f"  Connection not completed: {exc}")
        return None
    print(f"  Connected (account {account.id}).")
    return env_values(platform, account.id, auth_config_id)


def save_only(sdk: Any, settings: Settings, platforms: list[Platform]) -> int:
    values: dict[str, str] = {}
    for platform in platforms:
        account = active_account(list_accounts(sdk, settings.composio_user_id, platform))
        if account is None:
            print(f"  {platform.value}: no active connection, skipped")
            continue
        print(f"  {platform.value}: {account.id}")
        values.update(env_values(platform, account.id, auth_config_of(account)))
    save_env(values)
    return 0


def show(sdk: Any, settings: Settings, platforms: list[Platform]) -> None:
    for platform in platforms:
        accounts = list_accounts(sdk, settings.composio_user_id, platform)
        print(f"\n== {platform.value} ({len(accounts)} connection(s)) ==")
        for a in accounts:
            print(f"  {a.id}  status={getattr(a, 'status', '?')}  disabled={getattr(a, 'is_disabled', False)}  auth_config={auth_config_of(a)}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Connect apps to Composio and save their ids to .env")
    parser.add_argument("apps", nargs="*", help="linkedin, whatsapp, instagram and/or twitter (default: all)")
    parser.add_argument("--list", action="store_true", help="list existing connections and exit")
    parser.add_argument("--save-only", action="store_true", help="write the active connections' ids into .env and exit")
    parser.add_argument("--force", action="store_true", help="create a new connection even if one is active")
    parser.add_argument("--no-save", action="store_true", help="do not write anything into .env")
    parser.add_argument("--no-browser", action="store_true", help="print the link instead of opening the browser")
    parser.add_argument("--callback-url", help="page to open after approval (default: Composio's page)")
    parser.add_argument("--timeout", type=int, default=300, help="seconds to wait for approval (default 300)")
    parser.add_argument("--no-wait", action="store_true", help="print the link and exit without waiting")
    parser.add_argument("--user", help="email of a web-app user to connect for (default: the owner account)")
    args = parser.parse_args()
    valid = {p.value for p in Platform}
    if unknown := [a for a in args.apps if a not in valid]:
        parser.error(f"unknown app(s) {unknown}; choose from {sorted(valid)}")

    settings = get_settings()
    settings.ensure_directories()
    if args.user:
        composio_user = composio_user_for(settings, args.user)
        if composio_user is None:
            print(f"No web-app user with email {args.user}")
            return 1
        settings.composio_user_id = composio_user
        args.no_save = True  # the .env ids are the owner's; other users' accounts are found automatically
    client = ComposioClient(settings)
    if not client.configured:
        print("COMPOSIO_API_KEY is not set in .env")
        return 1
    sdk = client._get_sdk()
    platforms = [Platform(a) for a in args.apps] or list(Platform)
    print(f"Composio user id: {settings.composio_user_id}")

    if args.list:
        show(sdk, settings, platforms)
        return 0
    if args.save_only:
        return save_only(sdk, settings, platforms)

    results = {p: connect(sdk, settings, p, args) for p in platforms}
    print("\nSummary: " + ", ".join(f"{p.value}={'ok' if ok else 'failed'}" for p, ok in results.items()))
    if any(results.values()) and not args.no_save:
        print("Restart the API so it reads the new .env values.")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
