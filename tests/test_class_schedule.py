"""class_schedule: parsing the real catalogue markup and typed instructor changes."""

from __future__ import annotations

import httpx
import pytest
from bs4 import BeautifulSoup

from conftest import fixture_text, make_target
from tracker.kinds import class_schedule
from tracker.kinds.base import LoginNeeded, Snapshot
from tracker.runner import check_target

URL = "https://apps.ualberta.ca/catalogue/course/cmput/174"
PAGE = fixture_text("catalogue_cmput174.html")


def target(**options):
    return make_target("class_schedule", URL, label="CMPUT 174", id="cmput-174", **options)


# -- helpers that edit the saved page the way the catalogue would ----------


def _row(soup: BeautifulSoup, section: str, term: str = "Winter Term 2027"):
    for table in soup.find_all("table"):
        if table.find_previous("h2").get_text(strip=True) != term:
            continue
        for row in table.select("tbody tr"):
            if row.find("td").get_text(" ", strip=True).startswith(section + " "):
                return row
    raise AssertionError(f"{section} not in fixture")


def set_instructor(html: str, section: str, value: str | None, *, link: bool = True, term: str = "Winter Term 2027") -> str:
    soup = BeautifulSoup(html, "lxml")
    cell = _row(soup, section, term).find_all("td")[-1]
    cell.clear()
    if value is None:
        cell.append(soup.new_tag("div"))
    elif link:
        div = soup.new_tag("div")
        div.append("Primary Instructor: ")
        a = soup.new_tag("a", href="https://apps.ualberta.ca/catalogue/instructor/x")
        a.string = value
        div.append(a)
        cell.append(div)
    else:
        cell.string = value
    return str(soup)


def remove_section(html: str, section: str, term: str = "Winter Term 2027") -> str:
    soup = BeautifulSoup(html, "lxml")
    _row(soup, section, term).decompose()
    return str(soup)


def add_section(html: str, copy_of: str, new_name: str, class_number: str, term: str = "Winter Term 2027") -> str:
    soup = BeautifulSoup(html, "lxml")
    row = _row(soup, copy_of, term)
    new = BeautifulSoup(str(row), "lxml").find("tr")
    new.find("td").clear()
    new.find("td").append(f"{new_name} ({class_number})")
    row.insert_after(new)
    return str(soup)


def snap(html: str, **options) -> Snapshot:
    sections = class_schedule.parse_sections(html, options)
    return Snapshot(text=class_schedule._as_text(sections), data={"sections": sections})


def changes(old_html: str, new_html: str, **options):
    return class_schedule.compare(snap(old_html, **options), snap(new_html, **options), target(**options))


# -- parsing ----------------------------------------------------------------


def test_parses_every_section_with_term_and_instructor():
    sections = class_schedule.parse_sections(PAGE)
    assert len(sections) == 18
    b1 = sections["1980|LECTURE B1"]
    assert b1 == {
        "term": "Winter Term 2027",
        "term_code": "1980",
        "section": "LECTURE B1",
        "component": "LECTURE",
        "class_number": "77788",
        "instructors": ["Jamie Chen"],
    }
    assert sections["1980|LECTURE F20B"]["instructors"] == []
    assert sections["1970|LAB 801"]["component"] == "LAB"
    assert {s["term"] for s in sections.values()} == {"Fall Term 2026", "Winter Term 2027"}


def test_placeholder_words_count_as_no_instructor():
    page = set_instructor(PAGE, "LECTURE F20B", "Primary Instructor: TBA", link=False)
    page = set_instructor(page, "LECTURE F20C", "Waiting", link=False)
    sections = class_schedule.parse_sections(page)
    assert sections["1980|LECTURE F20B"]["instructors"] == []
    assert sections["1980|LECTURE F20C"]["instructors"] == []


def test_placeholders_come_from_config():
    page = set_instructor(PAGE, "LECTURE F20B", "Pending", link=False)
    assert class_schedule.parse_sections(page)["1980|LECTURE F20B"]["instructors"] == ["Pending"]
    custom = class_schedule.parse_sections(page, {"placeholders": ["", "Pending"]})
    assert custom["1980|LECTURE F20B"]["instructors"] == []


def test_filters_by_term_component_and_section():
    winter_lectures = class_schedule.parse_sections(PAGE, {"terms": ["winter"], "components": ["LECTURE"]})
    assert sorted(s["section"] for s in winter_lectures.values()) == [
        "LECTURE B1", "LECTURE F20A", "LECTURE F20B", "LECTURE F20C", "LECTURE F20D",
    ]
    one = class_schedule.parse_sections(PAGE, {"sections": ["LECTURE F20B"]})
    assert list(one) == ["1980|LECTURE F20B"]


# -- typed changes ----------------------------------------------------------


def test_instructor_assigned():
    after = set_instructor(PAGE, "LECTURE F20B", "Taylor Brooks")
    [change] = changes(PAGE, after)
    assert change.type == "instructor_assigned"
    assert change.summary == "CMPUT 174 LECTURE F20B (Winter Term 2027): Taylor Brooks assigned"
    assert change.before["instructors"] == []
    assert change.after["instructors"] == ["Taylor Brooks"]
    assert change.after["class_number"] == "82837"


def test_placeholder_to_name_is_assigned():
    before = set_instructor(PAGE, "LECTURE F20B", "TBA", link=False)
    after = set_instructor(PAGE, "LECTURE F20B", "Taylor Brooks")
    assert [c.type for c in changes(before, after)] == ["instructor_assigned"]


def test_instructor_changed_and_removed():
    changed = set_instructor(PAGE, "LECTURE B1", "Taylor Brooks")
    [change] = changes(PAGE, changed)
    assert change.type == "instructor_changed"
    assert change.summary == "CMPUT 174 LECTURE B1 (Winter Term 2027): Jamie Chen → Taylor Brooks"

    removed = set_instructor(PAGE, "LECTURE B1", None)
    [change] = changes(PAGE, removed)
    assert change.type == "instructor_removed"
    assert change.after["instructors"] == []


def test_section_added_without_and_with_instructor():
    added = add_section(PAGE, "LAB F22C", "LAB F22Z", "89999")
    [change] = changes(PAGE, added)
    assert change.type == "section_added"
    assert change.summary == "CMPUT 174 LAB F22Z (Winter Term 2027) added, no instructor yet"

    added = add_section(PAGE, "LECTURE B1", "LECTURE B2", "89998")  # copies B1's instructor
    assert [c.type for c in changes(PAGE, added)] == ["section_added", "instructor_assigned"]


def test_section_removed():
    [change] = changes(PAGE, remove_section(PAGE, "LECTURE F20D"))
    assert change.type == "section_removed"
    assert change.before["section"] == "LECTURE F20D"


def test_new_term_is_one_change_plus_assignments():
    without_fall = BeautifulSoup(PAGE, "lxml")
    without_fall.find("h2", id="1970").parent.decompose()
    types = [c.type for c in changes(str(without_fall), PAGE)]
    named_in_fall = sum(1 for s in class_schedule.parse_sections(PAGE).values() if s["term_code"] == "1970" and s["instructors"])
    assert named_in_fall == 8
    assert types == ["term_added"] + ["instructor_assigned"] * named_in_fall


def test_term_dropping_off_is_one_change():
    without_fall = BeautifulSoup(PAGE, "lxml")
    without_fall.find("h2", id="1970").parent.decompose()
    [change] = changes(PAGE, str(without_fall))
    assert change.type == "term_removed"
    assert change.summary == "CMPUT 174: Fall Term 2026 no longer listed (10 sections)"


def test_capacity_and_time_changes_are_ignored():
    soup = BeautifulSoup(PAGE, "lxml")
    row = _row(soup, "LECTURE B1")
    row.find("td", attrs={"data-card-title": "Capacity"}).span.string = "90"
    edited = str(soup).replace("12:30 - 13:50", "14:00 - 15:20")
    assert edited != PAGE
    assert changes(PAGE, edited) == []


# -- login walls ------------------------------------------------------------


def test_locked_locations_column_is_fine():
    page = PAGE.replace("CCIS L1-160", "Login to view Locations")
    assert len(class_schedule.parse_sections(page)) == 18


def test_instructors_behind_login_raise():
    page = PAGE.replace("<span>Instructor(s)</span>", "<span>Login to view Instructor(s)</span>")
    with pytest.raises(LoginNeeded):
        class_schedule.parse_sections(page)
    page = set_instructor(PAGE, "LECTURE B1", "Log in to view", link=False)
    with pytest.raises(LoginNeeded):
        class_schedule.parse_sections(page)


def test_login_needed_is_reported_once_then_recovers(web, http, store, settings):
    t = target()
    web.set(URL, PAGE)
    assert check_target(t, store, http, settings).status == "baseline"

    locked = PAGE.replace("<span>Instructor(s)</span>", "<span>Login to view Instructor(s)</span>")
    web.set(URL, locked)
    first = check_target(t, store, http, settings)
    assert first.status == "login_needed"
    assert [c.type for c in first.changes] == ["login_needed"]
    assert store.state(t.id).status == "login_needed"
    again = check_target(t, store, http, settings)
    assert again.status == "login_needed" and again.changes == []

    # The page goes public again, and meanwhile an instructor was assigned.
    web.set(URL, set_instructor(PAGE, "LECTURE F20B", "Taylor Brooks"))
    back = check_target(t, store, http, settings)
    assert [c.type for c in back.changes] == ["instructor_assigned"]
    assert store.state(t.id).status == "ok"


def test_redirect_to_login_page_is_login_needed(web, http, store, settings):
    login_url = "https://login.ualberta.ca/module.php/core/loginuserpass"
    web.pages[URL] = lambda request: httpx.Response(302, headers={"Location": login_url})
    web.set(login_url, "<html><body><form>CCID</form></body></html>")
    result = check_target(target(), store, http, settings)
    assert result.status == "login_needed"


def test_config_rejects_login_true():
    from tracker.config import ConfigError

    with pytest.raises(ConfigError, match="not built yet"):
        class_schedule.validate(target(login=True))
