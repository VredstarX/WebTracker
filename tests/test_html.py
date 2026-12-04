"""html: noise is ignored, real edits are detected, the first fetch is a baseline."""

from conftest import fixture_text, make_target
from tracker.kinds.html import page_text
from tracker.runner import check_target

URL = "https://example-course.github.io/"
IGNORE = [r"Last updated:.*", r"Page viewed \d+ times"]


def test_scripts_nav_footer_and_ignored_lines_are_dropped():
    text = page_text(fixture_text("course_page.html"), ignore=IGNORE)
    assert text.splitlines()[0] == "# CMPUT 999: Example Course"
    assert "Read the outline before the first lecture." in text  # links stay inline
    assert "3 | Testing" in text
    for noise in ("trackPageview", "Home", "Copyright", "Last updated", "viewed"):
        assert noise not in text


def test_noise_only_page_gives_identical_text():
    a = page_text(fixture_text("course_page.html"), ignore=IGNORE)
    b = page_text(fixture_text("course_page_noise.html"), ignore=IGNORE)
    assert a == b


def test_selector_limits_the_content():
    text = page_text(fixture_text("course_page.html"), selector="ul", ignore=IGNORE)
    assert text == "Assignment 1: due September 20\nAssignment 2: due October 4"


def test_baseline_then_noise_then_real_edit(web, http, store, settings):
    target = make_target("html", URL, ignore=IGNORE)

    web.set(URL, fixture_text("course_page.html"))
    first = check_target(target, store, http, settings)
    assert first.status == "baseline" and first.changes == []

    web.set(URL, fixture_text("course_page_noise.html"))
    assert check_target(target, store, http, settings).status == "unchanged"

    web.set(URL, fixture_text("course_page_edited.html"))
    result = check_target(target, store, http, settings)
    [change] = result.changes
    assert change.type == "content_changed"
    assert change.summary == "CMPUT 999: 3 lines added, 1 removed under Schedule"
    assert "-3 | Testing" in change.diff
    assert "+4 | Design patterns" in change.diff
    assert store.changes_after(0, 10)[0].summary == change.summary


def test_304_is_no_change_and_sends_validators(web, http, store, settings):
    target = make_target("html", URL)
    web.set(URL, fixture_text("course_page.html"), headers={"ETag": '"v1"', "Last-Modified": "Mon, 30 Nov 2026 14:02:00 GMT"})
    check_target(target, store, http, settings)

    web.set(URL, "", status=304)
    assert check_target(target, store, http, settings).status == "unchanged"
    last = web.requests[-1]
    assert last.headers["If-None-Match"] == '"v1"'
    assert last.headers["If-Modified-Since"] == "Mon, 30 Nov 2026 14:02:00 GMT"
    assert store.changes_after(0, 10) == []


def test_errors_are_recorded_not_changes(web, http, store, settings, clock):
    target = make_target("html", URL)
    web.set(URL, "boom", status=500)
    result = check_target(target, store, http, settings)
    assert result.status == "error"
    assert "HTTP 500" in result.error
    state = store.state(target.id)
    assert state.status == "error" and state.error_count == 1
    assert store.changes_after(0, 10) == []


def test_login_redirect_on_a_public_target_is_an_error(web, http, store, settings):
    import httpx

    target = make_target("html", URL)
    web.pages[URL] = lambda request: httpx.Response(302, headers={"Location": "https://example-course.github.io/login?next=/"})
    web.set("https://example-course.github.io/login?next=/", "<form>password</form>")
    result = check_target(target, store, http, settings)
    assert result.status == "error"
    assert "login page" in result.error
