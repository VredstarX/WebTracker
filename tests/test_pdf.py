"""pdf: compared by text, so a rebuilt file with the same words is not a change."""

from conftest import fixture_bytes, make_target
from tracker.runner import check_target

URL = "https://webdocs.example.ca/~prof/CMPUT999/syllabus.pdf"


def test_pdf_text_changes(web, http, store, settings):
    target = make_target("pdf", URL, ignore=[r"Last updated:.*"])

    web.set(URL, fixture_bytes("syllabus.pdf"))
    assert check_target(target, store, http, settings).status == "baseline"

    # Different bytes (new date, metadata) but the same text once ignored lines go.
    assert fixture_bytes("syllabus.pdf") != fixture_bytes("syllabus_rebuilt.pdf")
    web.set(URL, fixture_bytes("syllabus_rebuilt.pdf"))
    assert check_target(target, store, http, settings).status == "unchanged"

    web.set(URL, fixture_bytes("syllabus_changed.pdf"))
    [change] = check_target(target, store, http, settings).changes
    assert change.summary == "CMPUT 999: 2 lines added, 2 removed"
    assert "-Midterm 20%" in change.diff and "+Midterm 25%" in change.diff


def test_non_pdf_response_is_an_error(web, http, store, settings):
    web.set(URL, "<html>moved</html>")
    result = check_target(make_target("pdf", URL), store, http, settings)
    assert result.status == "error"
    assert "did not return a PDF" in result.error
