"""A small, polite HTTP client shared by every source kind.

What "polite" means here:
- a clear User-Agent naming the tool, with no personal info
- robots.txt is fetched per host and respected
- one request at a time, with a pause between requests to the same host
- conditional requests (ETag / If-Modified-Since); a 304 means "no change"
- a timeout on every request, and a short backoff on 429 and 5xx
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from tracker.config import Settings

# How long a fetched robots.txt is trusted before fetching it again.
ROBOTS_TTL = 24 * 3600
# Retries for 429 / 5xx / network errors, and the pause before each.
RETRY_DELAYS = (5.0, 20.0)
# Never wait longer than this for a server's Retry-After.
MAX_RETRY_AFTER = 120.0


class FetchError(Exception):
    """The page could not be fetched; the check is recorded as an error."""


class NotModified(Exception):
    """The server answered 304: nothing changed since the last fetch."""


@dataclass
class Fetched:
    url: str  # final URL after redirects
    status: int
    content: bytes
    text: str
    etag: str | None
    last_modified: str | None
    headers: httpx.Headers


class PoliteClient:
    def __init__(
        self,
        settings: Settings,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings
        self._sleep = sleep
        self._clock = clock
        self._client = httpx.Client(
            headers={"User-Agent": settings.user_agent},
            timeout=settings.timeout.total_seconds(),
            follow_redirects=True,
            transport=transport,
        )
        # One request at a time across the whole tracker keeps things simple
        # and guarantees "one request at a time per host".
        self._lock = threading.Lock()
        self._last_request: dict[str, float] = {}
        self._robots: dict[str, tuple[float, RobotFileParser]] = {}

    def close(self) -> None:
        self._client.close()

    # -- public ---------------------------------------------------------

    def get(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        headers: dict[str, str] | None = None,
        check_robots: bool = True,
    ) -> Fetched:
        """GET a URL politely. Raises NotModified on 304, FetchError on failure.

        `check_robots=False` is only for APIs meant for programs (the GitHub
        REST API), never for web pages.
        """
        if check_robots and not self.allowed(url):
            raise FetchError(f"robots.txt disallows {url}")
        send = dict(headers or {})
        if etag:
            send["If-None-Match"] = etag
        if last_modified:
            send["If-Modified-Since"] = last_modified

        response = self._request_with_retries(url, send)
        if response.status_code == 304:
            raise NotModified()
        if response.status_code >= 400:
            raise FetchError(f"HTTP {response.status_code} from {url}")
        return Fetched(
            url=str(response.url),
            status=response.status_code,
            content=response.content,
            text=response.text,
            etag=response.headers.get("ETag"),
            last_modified=response.headers.get("Last-Modified"),
            headers=response.headers,
        )

    def allowed(self, url: str) -> bool:
        """True if robots.txt for the URL's host lets this tool fetch it."""
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        cached = self._robots.get(origin)
        if cached is None or self._clock() - cached[0] > ROBOTS_TTL:
            cached = (self._clock(), self._load_robots(origin))
            self._robots[origin] = cached
        agent = self.settings.user_agent.split("/")[0]
        return cached[1].can_fetch(agent, url)

    # -- internals ------------------------------------------------------

    def _load_robots(self, origin: str) -> RobotFileParser:
        parser = RobotFileParser()
        try:
            response = self._request_with_retries(origin + "/robots.txt", {})
        except FetchError as exc:
            raise FetchError(f"could not read {origin}/robots.txt: {exc}") from None
        if response.status_code in (401, 403):
            parser.disallow_all = True  # the usual reading of a forbidden robots.txt
        elif response.status_code >= 400:
            parser.allow_all = True  # no robots.txt: everything is allowed
        else:
            parser.parse(response.text.splitlines())
        return parser

    def _request_with_retries(self, url: str, headers: dict[str, str]) -> httpx.Response:
        attempts = len(RETRY_DELAYS) + 1
        for attempt in range(attempts):
            last = attempt == attempts - 1
            try:
                response = self._send(url, headers)
            except httpx.HTTPError as exc:
                if last:
                    raise FetchError(f"{type(exc).__name__} fetching {url}: {exc}") from None
                self._sleep(RETRY_DELAYS[attempt])
                continue
            if response.status_code == 429 or response.status_code >= 500:
                if last:
                    return response
                self._sleep(self._retry_wait(response, RETRY_DELAYS[attempt]))
                continue
            return response
        raise AssertionError("unreachable")

    def _send(self, url: str, headers: dict[str, str]) -> httpx.Response:
        host = urlsplit(url).netloc
        with self._lock:
            last = self._last_request.get(host)
            gap = self.settings.host_delay.total_seconds()
            if last is not None:
                wait = last + gap - self._clock()
                if wait > 0:
                    self._sleep(wait)
            try:
                return self._client.get(url, headers=headers)
            finally:
                self._last_request[host] = self._clock()

    @staticmethod
    def _retry_wait(response: httpx.Response, default: float) -> float:
        value = response.headers.get("Retry-After", "")
        if value.isdigit():
            return min(float(value), MAX_RETRY_AFTER)
        return default
