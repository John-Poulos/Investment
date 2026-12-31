"""The one SEC HTTP client (M00_SEC_DATA rules 1-5).

- One rate limiter for every SEC call in the process, across threads (5 req/s).
- `SEC_USER_AGENT` (name + email) required; placeholders rejected.
- 5xx and network errors retry with exponential backoff; other 4xx fail.
- 404 is `NotFound` (no file at that URL), never a failure and never "no data".
- A throttle (429, or SEC's block page under any status) opens a breaker that
  fails every SEC call fast for ≥ 10 minutes. A bare 403 is a failure, not a
  throttle (Archives return 403 for files not published yet); 3 in a row trip it.
  A caller that expects "not published yet" (the daily index) passes `missing_403`:
  that 403 neither adds to nor resets the streak (D-SEC-33).
- Raw responses are cached by URL + params with a caller-supplied TTL.
  Failures are never cached; 404s are cached briefly and labeled not_found.
"""

from __future__ import annotations

import json
import os
import random
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from urllib.parse import urlencode

import requests

from engine.sec.results import Failed, NotFound, Ok, Result

# SEC publishes 10/s per user. Live 2026-10-07: ~15 min sustained at 7.5–8/s (Form 4
# backfill) drew a 429 block, so long runs pace at 5/s (CLAUDE.md: target <= 8).
TARGET_RATE_PER_S = 5.0
BREAKER_SECONDS = 600.0  # rule 4: pause all SEC calls ≥ 10 min after a throttle
NOT_FOUND_TTL_S = 6 * 3600  # 404s are cached briefly so a broken link is not re-hit
MAX_ATTEMPTS = 4
TIMEOUT_S = 30.0
# SEC's block page; a bare 403 is not a throttle (Archives answer 403 for files that do
# not exist yet, e.g. a daily index for a day still in progress). Live 2026-10-07.
THROTTLE_MARKERS = (b"Request Rate Threshold Exceeded", b"Undeclared Automated Tool")
BARE_403_LIMIT = 3  # this many 403s in a row without the block page still trip the breaker

_PLACEHOLDER_AGENTS = (
    "example.com",
    "your@email",
    "your name",
    "pharmaagent",
)
_AGENT_RE = re.compile(r"^\S.*\s\S+@\S+\.\S+$")


class UserAgentError(ValueError):
    pass


def validate_user_agent(agent: str | None) -> str:
    """Return the agent if it looks like 'Name email@domain'; raise otherwise."""
    agent = (agent or "").strip()
    if not agent:
        raise UserAgentError("SEC_USER_AGENT is not set (expected 'Your Name you@domain.com')")
    if not _AGENT_RE.match(agent):
        raise UserAgentError("SEC_USER_AGENT must be a name followed by an email address")
    lowered = agent.lower()
    if any(p in lowered for p in _PLACEHOLDER_AGENTS):
        raise UserAgentError("SEC_USER_AGENT is a placeholder; use your own name and email")
    return agent


def user_agent_from_env() -> str:
    """Load .env (if present) and validate SEC_USER_AGENT. Call once at startup."""
    from dotenv import load_dotenv

    load_dotenv()
    return validate_user_agent(os.getenv("SEC_USER_AGENT"))


def utc_now() -> datetime:
    return datetime.now(UTC)


def iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


def cache_key(url: str, params: Mapping[str, Any] | None) -> str:
    if not params:
        return url
    return f"{url}?{urlencode(sorted((str(k), str(v)) for k, v in params.items()))}"


def is_throttle(status: int, body: bytes) -> bool:
    head = body[:50_000]
    return status == 429 or any(marker in head for marker in THROTTLE_MARKERS)


def body_snippet(body: bytes, limit: int = 200) -> str:
    text = re.sub(r"<[^>]+>", " ", body[:4000].decode("utf-8", errors="replace"))
    return " ".join(text.split())[:limit]


# --- Collaborators (protocols so tests and storage plug in) ------------------


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes
    headers: Mapping[str, str]


class Transport(Protocol):
    def __call__(
        self, url: str, params: Mapping[str, Any] | None, headers: Mapping[str, str]
    ) -> Response: ...


@dataclass(frozen=True)
class CachedResponse:
    status: int
    body: bytes
    content_type: str
    outcome: str  # "ok" | "not_found"
    fetched_at: str


class Cache(Protocol):
    def get(self, key: str, now: datetime) -> CachedResponse | None: ...

    def put(
        self,
        key: str,
        url: str,
        status: int,
        body: bytes,
        content_type: str,
        outcome: str,
        fetched_at: datetime,
        expires_at: datetime,
    ) -> None: ...


class FetchLog(Protocol):
    def write(
        self,
        url: str,
        outcome: str,
        detail: str,
        status: int | None,
        from_cache: bool,
        at: datetime,
    ) -> None: ...


class RequestsTransport:
    """Default transport: one requests.Session per thread."""

    def __init__(self, timeout: float = TIMEOUT_S) -> None:
        self._local = threading.local()
        self._timeout = timeout

    def __call__(
        self, url: str, params: Mapping[str, Any] | None, headers: Mapping[str, str]
    ) -> Response:
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            self._local.session = session
        resp = session.get(url, params=params, headers=dict(headers), timeout=self._timeout)
        return Response(resp.status_code, resp.content, dict(resp.headers))


# --- Rate limiter and breaker -------------------------------------------------


class RateLimiter:
    """Spaces calls evenly at `rate` per second across all threads."""

    def __init__(
        self,
        rate: float = TARGET_RATE_PER_S,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._interval = 1.0 / rate
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._next = 0.0

    def acquire(self) -> None:
        with self._lock:
            now = self._clock()
            slot = max(now, self._next)
            self._next = slot + self._interval
        if slot > now:
            self._sleep(slot - now)


class Breaker:
    """Opens on a throttle; while open, every SEC call fails fast."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._open_until = 0.0

    def trip(self, seconds: float = BREAKER_SECONDS) -> None:
        with self._lock:
            self._open_until = max(self._open_until, self._clock() + seconds)

    def remaining(self) -> float:
        with self._lock:
            return max(0.0, self._open_until - self._clock())


# --- Client -------------------------------------------------------------------


class NullLog:
    def write(self, *args: Any, **kwargs: Any) -> None:
        pass


class SecClient:
    def __init__(
        self,
        user_agent: str,
        *,
        transport: Transport | None = None,
        cache: Cache | None = None,
        log: FetchLog | None = None,
        limiter: RateLimiter | None = None,
        breaker: Breaker | None = None,
        now: Callable[[], datetime] = utc_now,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.user_agent = validate_user_agent(user_agent)
        self._transport = transport or RequestsTransport()
        self._cache = cache
        self._log = log or NullLog()
        self._limiter = limiter or _shared_limiter()
        self._breaker = breaker or _shared_breaker()
        self._now = now
        self._sleep = sleep
        self._bare_403 = 0
        self._bare_403_lock = threading.Lock()

    def _headers(self) -> dict[str, str]:
        return {"User-Agent": self.user_agent, "Accept-Encoding": "gzip, deflate"}

    def paused_for(self) -> float:
        """Seconds the throttle breaker stays open (0 = calls allowed). Batch jobs whose
        helpers fold failures into a count use it to stop on a throttle."""
        return self._breaker.remaining()

    def get_bytes(
        self,
        url: str,
        params: Mapping[str, Any] | None = None,
        *,
        ttl_s: float,
        fresh: bool = False,
        missing_403: bool = False,
    ) -> Result[bytes]:
        """`fresh=True` skips the cached copy (still caches the new response).
        `missing_403=True`: a bare 403 is an expected answer here (file not published yet),
        so it stays out of the bare-403 streak; a throttle page or 429 still trips."""
        key = cache_key(url, params)
        now = self._now()

        if self._cache is not None and ttl_s > 0 and not fresh:
            hit = self._cache.get(key, now)
            if hit is not None:
                self._log.write(key, hit.outcome, "cache hit", hit.status, True, now)
                if hit.outcome == "not_found":
                    return NotFound(key, hit.status, from_cache=True)
                return Ok(hit.body, source_ref=key, fetched_at=hit.fetched_at, from_cache=True)

        result, resp = self._fetch(url, params, key, missing_403)
        if isinstance(result, Ok | NotFound) and resp is not None and self._cache is not None:
            outcome = "ok" if isinstance(result, Ok) else "not_found"
            life = ttl_s if outcome == "ok" else min(ttl_s, NOT_FOUND_TTL_S)
            if life > 0:
                fetched = self._now()
                self._cache.put(
                    key,
                    url,
                    resp.status,
                    resp.body,
                    resp.headers.get("Content-Type", ""),
                    outcome,
                    fetched,
                    fetched + timedelta(seconds=life),
                )
        return result

    def get_json(
        self,
        url: str,
        params: Mapping[str, Any] | None = None,
        *,
        ttl_s: float,
        fresh: bool = False,
    ) -> Result[Any]:
        result = self.get_bytes(url, params, ttl_s=ttl_s, fresh=fresh)
        if not isinstance(result, Ok):
            return result
        try:
            data = json.loads(result.data)
        except ValueError as exc:
            return Failed(f"invalid JSON: {exc}", url=url)
        return Ok(
            data,
            source_ref=result.source_ref,
            fetched_at=result.fetched_at,
            from_cache=result.from_cache,
        )

    def get_text(
        self,
        url: str,
        params: Mapping[str, Any] | None = None,
        *,
        ttl_s: float,
        fresh: bool = False,
        missing_403: bool = False,
    ) -> Result[str]:
        result = self.get_bytes(url, params, ttl_s=ttl_s, fresh=fresh, missing_403=missing_403)
        if not isinstance(result, Ok):
            return result
        return Ok(
            result.data.decode("utf-8", errors="replace"),
            source_ref=result.source_ref,
            fetched_at=result.fetched_at,
            from_cache=result.from_cache,
        )

    def _fetch(
        self, url: str, params: Mapping[str, Any] | None, key: str, missing_403: bool = False
    ) -> tuple[Result[bytes], Response | None]:
        last: Failed | None = None
        for attempt in range(MAX_ATTEMPTS):
            wait = self._breaker.remaining()
            if wait > 0:
                failed = Failed(
                    f"throttle breaker open; SEC calls paused for {wait:.0f}s more",
                    url=url,
                    throttled=True,
                )
                self._log.write(key, "throttled", failed.reason, None, False, self._now())
                return failed, None

            self._limiter.acquire()
            try:
                resp = self._transport(url, params, self._headers())
            except requests.RequestException as exc:
                last = Failed(f"network error: {exc}", url=url)
                self._log.write(key, "failed", last.reason, None, False, self._now())
                self._backoff(attempt)
                continue

            if is_throttle(resp.status, resp.body):
                retry_after = _retry_after_s(resp.headers)
                self._breaker.trip(max(BREAKER_SECONDS, retry_after))
                detail = (f"throttled (HTTP {resp.status}); breaker open {BREAKER_SECONDS:.0f}s+; "
                          f"body: {body_snippet(resp.body)}")  # fmt: skip
                self._log.write(key, "throttled", detail, resp.status, False, self._now())
                return Failed(detail, url=url, status=resp.status, throttled=True), None

            if resp.status == 403 and missing_403:
                detail = f"HTTP 403 (not published yet); body: {body_snippet(resp.body)}"
                self._log.write(key, "failed", detail, 403, False, self._now())
                return Failed(detail, url=url, status=403), None

            if resp.status == 403:
                with self._bare_403_lock:
                    self._bare_403 += 1
                    streak = self._bare_403
                snippet = body_snippet(resp.body)
                if streak >= BARE_403_LIMIT:
                    self._breaker.trip(BREAKER_SECONDS)
                    detail = (f"{streak} HTTP 403s in a row without SEC's throttle page; treated "
                              f"as a throttle, breaker open; body: {snippet}")  # fmt: skip
                    self._log.write(key, "throttled", detail, 403, False, self._now())
                    return Failed(detail, url=url, status=403, throttled=True), None
                detail = (
                    f"HTTP 403 (access denied; often a file not published yet); body: {snippet}"
                )
                self._log.write(key, "failed", detail, 403, False, self._now())
                return Failed(detail, url=url, status=403), None

            if resp.status >= 500:
                last = Failed(f"HTTP {resp.status}", url=url, status=resp.status)
                self._log.write(key, "failed", last.reason, resp.status, False, self._now())
                self._backoff(attempt)
                continue

            if resp.status < 400 or resp.status == 404:
                with self._bare_403_lock:
                    self._bare_403 = 0

            if resp.status == 404:
                self._log.write(
                    key, "not_found", "HTTP 404: no file at this URL", 404, False, self._now()
                )
                return NotFound(key), resp

            if resp.status >= 400:
                failed = Failed(f"HTTP {resp.status}", url=url, status=resp.status)
                self._log.write(key, "failed", failed.reason, resp.status, False, self._now())
                return failed, None

            fetched_at = iso(self._now())
            self._log.write(key, "ok", f"{len(resp.body)} bytes", resp.status, False, self._now())
            return Ok(resp.body, source_ref=key, fetched_at=fetched_at), resp

        assert last is not None
        return Failed(
            f"gave up after {MAX_ATTEMPTS} attempts: {last.reason}", url=url, status=last.status
        ), None

    def _backoff(self, attempt: int) -> None:
        if attempt < MAX_ATTEMPTS - 1:
            self._sleep((2**attempt) + random.uniform(0, 0.5))


def _retry_after_s(headers: Mapping[str, str]) -> float:
    value = next((v for k, v in headers.items() if k.lower() == "retry-after"), "")
    try:
        return float(value)
    except ValueError:
        return 0.0


_LIMITER: RateLimiter | None = None
_BREAKER: Breaker | None = None
_SHARED_LOCK = threading.Lock()


def _shared_limiter() -> RateLimiter:
    global _LIMITER
    with _SHARED_LOCK:
        if _LIMITER is None:
            _LIMITER = RateLimiter()
        return _LIMITER


def _shared_breaker() -> Breaker:
    global _BREAKER
    with _SHARED_LOCK:
        if _BREAKER is None:
            _BREAKER = Breaker()
        return _BREAKER
