"""Filesystem safety helpers: traversal-safe paths and SSRF-safe URL validation."""
from __future__ import annotations

import ipaddress
import re
import socket
import uuid
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from app.config import PROJECT_ROOT

_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,150}$")


class UnsafePathError(ValueError):
    pass


class UnsafeURLError(ValueError):
    pass


def unique_filename(extension: str, prefix: str = "") -> str:
    ext = extension.lower().lstrip(".")
    if not re.fullmatch(r"[a-z0-9]{2,5}", ext):
        raise UnsafePathError(f"Bad extension: {extension}")
    return f"{prefix}{uuid.uuid4().hex}.{ext}"


def safe_join(base_dir: Path, filename: str) -> Path:
    """Resolve ``filename`` inside ``base_dir``; reject anything that escapes it."""
    if not filename or not _SAFE_NAME_RE.match(filename) or ".." in filename:
        raise UnsafePathError("Invalid file name")
    base = base_dir.resolve()
    candidate = (base / filename).resolve()
    if candidate.parent != base:
        raise UnsafePathError("Path escapes the allowed directory")
    return candidate


def to_project_relative(path: Path) -> str:
    try:
        return path.resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def resolve_project_path(relative: str, allowed_dirs: list[Path]) -> Path:
    """Turn a stored project-relative path back into an absolute path within allowed dirs."""
    candidate = (PROJECT_ROOT / relative).resolve()
    for allowed in allowed_dirs:
        if candidate.parent == allowed.resolve():
            return candidate
    raise UnsafePathError("Stored path is outside the allowed media directories")


def _is_public_ip(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    return not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or (addr.version == 6 and addr.ipv4_mapped is not None and not _is_public_ip(str(addr.ipv4_mapped)))
    )


def validate_public_url(url: str, *, allowed_schemes: tuple[str, ...] = ("https",), resolve: bool = True) -> str:
    """SSRF guard: only allow http(s) URLs whose host resolves exclusively to public addresses."""
    parsed = urlparse(url)
    if parsed.scheme not in allowed_schemes:
        raise UnsafeURLError(f"URL scheme '{parsed.scheme}' not allowed")
    if not parsed.hostname or parsed.username or parsed.password:
        raise UnsafeURLError("URL must have a host and no credentials")
    host = parsed.hostname
    try:
        ipaddress.ip_address(host)
        literal: Optional[str] = host
    except ValueError:
        literal = None
    if literal is not None:
        if not _is_public_ip(literal):
            raise UnsafeURLError("URL points to a non-public address")
        return url
    if host.lower() in {"localhost", "metadata.google.internal"} or host.lower().endswith(".local"):
        raise UnsafeURLError("URL host not allowed")
    if resolve:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
        except socket.gaierror as exc:
            raise UnsafeURLError(f"Cannot resolve host {host}") from exc
        if not infos or not all(_is_public_ip(info[4][0]) for info in infos):
            raise UnsafeURLError("URL resolves to a non-public address")
    return url
