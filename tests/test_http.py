"""Politeness: User-Agent, robots.txt, per-host spacing, retries."""

import httpx
import pytest

from tracker.http import FetchError, NotModified

URL = "https://example.org/page"


def test_user_agent_has_no_personal_info(web, http):
    web.set(URL, "hi")
    http.get(URL)
    assert web.requests[-1].headers["User-Agent"] == "page-tracker/0.1 (personal change monitor)"


def test_robots_disallow_blocks_the_page(web, http):
    web.set("https://example.org/robots.txt", "User-agent: *\nDisallow: /page\n")
    web.set(URL, "hi")
    with pytest.raises(FetchError, match="robots.txt disallows"):
        http.get(URL)
    assert web.urls() == ["https://example.org/robots.txt"]


def test_robots_read_once_per_host(web, http):
    web.set(URL, "hi")
    web.set("https://example.org/other", "hi")
    http.get(URL)
    http.get("https://example.org/other")
    assert web.urls().count("https://example.org/robots.txt") == 1


def test_same_host_requests_are_spaced_out(web, http, clock):
    web.set(URL, "hi")
    http.get(URL)  # robots.txt + page
    http.get(URL)
    assert clock.sleeps == [3.0, 3.0]


def test_304_raises_not_modified(web, http):
    web.set(URL, "", status=304)
    with pytest.raises(NotModified):
        http.get(URL, etag='"x"')
    assert web.requests[-1].headers["If-None-Match"] == '"x"'


def test_429_waits_for_retry_after_then_succeeds(web, http, clock):
    answers = iter([httpx.Response(429, headers={"Retry-After": "30"}), httpx.Response(200, text="ok")])
    web.pages[URL] = lambda request: next(answers)
    assert http.get(URL).text == "ok"
    assert 30.0 in clock.sleeps


def test_server_errors_give_up_after_retries(web, http, clock):
    web.set(URL, "down", status=503)
    with pytest.raises(FetchError, match="HTTP 503"):
        http.get(URL)
    assert web.urls().count(URL) == 3
    assert 5.0 in clock.sleeps and 20.0 in clock.sleeps
