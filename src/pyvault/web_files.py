"""The web client as a fixed set of responses, prepared once when the service starts.

Security invariants:
* A request only looks up a key in a dictionary. It never becomes a path on the disk, so there is
  nothing to traverse and no file outside the package can be served.
* Every response carries the same strict headers: only our own scripts, styles and fonts, no inline
  code, no framing, no referrer.

These headers protect visitors against injected content. They do not protect them against whoever
runs this service or its tunnel: that party chooses the JavaScript (docs/threat_model.md).
"""

from __future__ import annotations

import ipaddress
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from .config import MAX_WRITE_BUFFER
from .exceptions import UsageError

if TYPE_CHECKING:
    from importlib.resources.abc import Traversable

# BoundedConnection cuts a connection with more unread output than MAX_WRITE_BUFFER.
MAX_PAGE_SIZE = MAX_WRITE_BUFFER // 2

_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".txt": "text/plain; charset=utf-8",
}

SECURITY_HEADERS: Mapping[str, str] = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
        "img-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; "
        "frame-ancestors 'none'; require-trusted-types-for 'script'; trusted-types 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cache-Control": "no-cache",
}


@dataclass(frozen=True)
class Page:
    content_type: str
    body: bytes


Pages = Mapping[str, Callable[[], Page]]
"""URL path -> function that returns the response. Everything else is a 404."""


def _walk(folder: Traversable, prefix: str) -> dict[str, Page]:
    out: dict[str, Page] = {}
    for item in folder.iterdir():
        if item.is_dir():
            out |= _walk(item, f"{prefix}{item.name}/")
            continue
        suffix = item.name[item.name.rfind(".") :]
        if suffix not in _TYPES:
            continue
        body = item.read_bytes()  # our own packaged files, a few KiB each
        if len(body) > MAX_PAGE_SIZE:
            raise UsageError(f"web file too large to serve: {prefix}{item.name}")
        out[prefix + item.name] = Page(_TYPES[suffix], body)
    return out


def load_pages() -> dict[str, Callable[[], Page]]:
    from importlib import resources  # only the service needs it; transfers have a memory limit

    files = _walk(resources.files(__package__).joinpath("web"), "/")
    if "/index.html" not in files:
        raise UsageError("the web files are missing from this installation")
    files["/"] = files.pop("/index.html")

    def fixed(page: Page) -> Callable[[], Page]:
        return lambda: page

    return {path: fixed(page) for path, page in files.items()}


def service_pages(access_required: bool) -> dict[str, Callable[[], Page]]:
    """The website and its two small answers, without statistics."""
    flag = b"true" if access_required else b"false"
    info = Page("application/json", b'{"access_required":%s}' % flag)
    off = Page("application/json", b'{"status":"off"}')
    return load_pages() | {"/api/info": lambda: info, "/api/stats": lambda: off}


def check_origin(text: str) -> str:
    """One exact web origin, such as https://name.example. http only for this computer."""
    try:
        parts = urlsplit(text.strip())
        host, port = parts.hostname, parts.port
    except ValueError:
        host, port, parts = None, None, urlsplit("")
    extra = parts.path not in ("", "/") or parts.query or parts.fragment or "@" in parts.netloc
    if not host or extra or "*" in host or parts.scheme not in ("http", "https"):
        raise UsageError("a web origin looks like https://name.example, without a path")
    if parts.scheme == "http" and not _is_this_computer(host):
        raise UsageError("a web origin must use https:// (browsers also need it for encryption)")
    shown = f"[{host}]" if ":" in host else host
    default = {"http": 80, "https": 443}[parts.scheme]
    return f"{parts.scheme}://{shown}" + (f":{port}" if port and port != default else "")


def _is_this_computer(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
