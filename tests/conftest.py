"""Shared test helpers. No test touches the network: every request goes to FakeWeb."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Callable

import httpx
import pytest

from tracker.config import Settings, Target
from tracker.db import Store
from tracker.http import PoliteClient

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class FakeWeb:
    """A tiny fake internet. Set what each URL returns; it records every request.

    web.pages[url] is either an httpx.Response or a function(request) -> Response.
    robots.txt allows everything unless set.
    """

    def __init__(self) -> None:
        self.pages: dict[str, httpx.Response | Callable[[httpx.Request], httpx.Response]] = {}
        self.requests: list[httpx.Request] = []

    def set(self, url: str, body: str | bytes = "", status: int = 200, headers: dict | None = None) -> None:
        content = body.encode() if isinstance(body, str) else body
        self.pages[url] = httpx.Response(status, content=content, headers=headers or {})

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        page = self.pages.get(url)
        if page is None:
            if url.endswith("/robots.txt"):
                return httpx.Response(200, text="User-agent: *\nAllow: /\n")
            return httpx.Response(404, text="not found")
        return page(request) if callable(page) else page

    def urls(self) -> list[str]:
        return [str(r.url) for r in self.requests]


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def settings() -> Settings:
    return Settings(host_delay=timedelta(seconds=3))


@pytest.fixture
def web() -> FakeWeb:
    return FakeWeb()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def http(settings: Settings, web: FakeWeb, clock: FakeClock) -> PoliteClient:
    client = PoliteClient(settings, transport=httpx.MockTransport(web.handler), sleep=clock.sleep, clock=clock.time)
    yield client
    client.close()


@pytest.fixture
def store(tmp_path: Path) -> Store:
    s = Store(tmp_path / "tracker.db")
    yield s
    s.close()


def make_target(kind: str, url: str, label: str = "CMPUT 999", id: str = "t1", **options) -> Target:
    return Target(id=id, label=label, url=url, kind=kind, options=options)
