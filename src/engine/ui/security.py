"""Which requests the local app answers (AUD-59, D-UI-61) and where it may redirect.

The app has no login: binding to 127.0.0.1 keeps other computers out, but not a web page
open in the owner's own browser. Two checks close that:

- **Host.** The Host header must name this PC (or the configured host). A page on
  evil.example whose name is re-pointed at 127.0.0.1 (DNS rebinding) sends its own name.
- **Origin.** A request that may change something (not GET, HEAD or OPTIONS) must come from
  the app's own pages: `Sec-Fetch-Site` same-origin or none, and an `Origin`, when sent,
  equal to the Host. Clients that send neither header are not browsers (scripts, tests) and
  pass: another site's page cannot leave both out.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

LOCAL_HOSTS: tuple[str, ...] = ("127.0.0.1", "localhost", "::1")
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def host_name(netloc: str) -> str:
    """The lower-case host of a Host header or netloc, without port or IPv6 brackets;
    "" when it is not one plain host (user info, spaces, a bad port)."""
    try:
        parts = urlsplit(f"//{netloc}")
        _ = parts.port  # ValueError when it is not a port
        name = parts.hostname or ""
    except ValueError:
        return ""
    plain = parts.netloc == netloc and "@" not in netloc and netloc == netloc.strip()
    return name if plain else ""


def same_origin(headers: Headers) -> bool:
    """Whether an unsafe request comes from the app's own page (or from no browser)."""
    site, origin = headers.get("sec-fetch-site"), headers.get("origin")
    if site is not None and site.lower() not in ("same-origin", "none"):
        return False
    if origin is None:
        return True
    if origin == "null":  # sandboxed or stripped: only the browser's own word clears it
        return site is not None and site.lower() == "same-origin"
    try:
        return urlsplit(origin).netloc.lower() == headers.get("host", "").lower()
    except ValueError:
        return False


class LocalOnly:
    """ASGI middleware: the two checks above, before any route runs."""

    def __init__(self, app: ASGIApp, hosts: tuple[str, ...]) -> None:
        self.app = app
        self.hosts = frozenset(h.lower() for h in hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        refused = None
        if host_name(headers.get("host", "")) not in self.hosts:
            refused = PlainTextResponse(
                "Refused: this app answers only on its own address (http://127.0.0.1:<port>).", 400
            )
        elif scope["method"] not in SAFE_METHODS and not same_origin(headers):
            refused = PlainTextResponse(
                "Refused: this change was sent from another site, not from the app's own page. "
                "Nothing was changed.",
                403,
            )
        await (refused or self.app)(scope, receive, send)


def local_path(target: str, default: str) -> str:
    """`target` when it is a path on this app, else `default`. Browsers read `//host`,
    `/\\host` and a tab or newline between the slashes as another site."""
    ok = (
        target.startswith("/")
        and not target.startswith("//")
        and "\\" not in target
        and target.isprintable()
    )
    return target if ok else default
