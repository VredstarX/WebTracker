"""`class_schedule`: a UAlberta catalogue course page, compared section by section.

Reads every term on the page (e.g. https://apps.ualberta.ca/catalogue/course/cmput/174)
and, for each section, its term, name, class number and instructor(s). Changes are
typed, so a client can single out `instructor_assigned`.

Options:
    terms        = ["Winter"]       only terms whose name contains one of these (default: all)
    components   = ["LECTURE"]      only these section types (default: all, labs included)
    sections     = ["LECTURE A1"]   only these sections (default: all)
    placeholders = ["", "TBA"]      instructor values that mean "nobody yet"
    login        = false            logged-in fetching is not built yet

Most targets come from the [catalogue] block in the config rather than being
written out one by one.
"""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup, Tag

from tracker.config import ConfigError, Target
from tracker.kinds.base import Change, FetchContext, LoginNeeded, Snapshot
from tracker.kinds.login import check_not_login_page

DEFAULT_PLACEHOLDERS = ["", "TBA", "TBD", "Waiting", "Staff", "To be announced"]

_SECTION = re.compile(r"^(?P<name>(?P<component>[A-Z][A-Z ]*?)\s+\S+)\s*\((?P<number>\d+)\)")
_ROLE_LABEL = re.compile(r"^[A-Za-z ]*Instructors?\s*:\s*", re.I)
_LOGIN = re.compile(r"\blog\s*-?\s*in\b|\bsign\s*-?\s*in\b", re.I)


def validate(target: Target) -> None:
    if target.options.get("login"):
        raise ConfigError(
            "login = true is not built yet. The catalogue shows instructors without a login today; "
            "if that changes the tracker reports login_needed, and the browser login (option A) gets built then."
        )
    for key in ("terms", "components", "sections", "placeholders"):
        if not isinstance(target.options.get(key, []), list):
            raise ConfigError(f"{key} must be a list")


def fetch(target: Target, ctx: FetchContext) -> Snapshot:
    previous = ctx.previous
    page = ctx.http.get(
        target.url,
        etag=previous.etag if previous else None,
        last_modified=previous.last_modified if previous else None,
    )
    check_not_login_page(target, page.url, login_needed=True)
    sections = parse_sections(page.text, target.options)
    return Snapshot(
        text=_as_text(sections),
        data={"sections": sections},
        etag=page.etag,
        last_modified=page.last_modified,
    )


# -- parsing --------------------------------------------------------------


def parse_sections(html: str, options: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Every section on the page, keyed by "<term code>|<section name>"."""
    options = options or {}
    placeholders = {p.strip().lower() for p in options.get("placeholders", DEFAULT_PLACEHOLDERS)}
    soup = BeautifulSoup(html, "lxml")
    if soup.find("h1") is None:
        raise ValueError("no course title on the page; the catalogue layout may have changed")

    sections: dict[str, dict[str, Any]] = {}
    for table in soup.find_all("table"):
        heading = table.find_previous("h2")
        if heading is None:
            continue
        term = heading.get_text(" ", strip=True)
        term_code = heading.get("id") or term
        column = _instructor_column(table)
        for row in table.select("tbody tr"):
            cells = row.find_all("td")
            if not cells:
                continue
            match = _SECTION.match(cells[0].get_text(" ", strip=True))
            if not match:
                continue
            cell = cells[column] if column < len(cells) else None
            section = {
                "term": term,
                "term_code": term_code,
                "section": match["name"],
                "component": match["component"].strip(),
                "class_number": match["number"],
                "instructors": _instructors(cell, placeholders),
            }
            if _wanted(section, options):
                sections[f"{term_code}|{section['section']}"] = section
    return sections


def _instructor_column(table: Tag) -> int:
    headers = [th.get_text(" ", strip=True) for th in table.select("thead th")]
    for index, text in enumerate(headers):
        if "instructor" in text.lower():
            if _LOGIN.search(text):
                raise LoginNeeded(f"the catalogue hides instructors behind a login (column says {text!r})")
            return index
    table_text = table.get_text(" ", strip=True)
    if _LOGIN.search(table_text) and "instructor" in table_text.lower():
        raise LoginNeeded("the catalogue hides instructors behind a login")
    raise ValueError(f"no Instructor column in a section table (columns: {headers}); the layout may have changed")


def _instructors(cell: Tag | None, placeholders: set[str]) -> list[str]:
    if cell is None:
        return []
    text = cell.get_text(" ", strip=True)
    if _LOGIN.search(text):
        raise LoginNeeded(f"the catalogue hides instructors behind a login (cell says {text!r})")
    links = [a.get_text(" ", strip=True) for a in cell.find_all("a")]
    if links:
        names = links
    else:
        # No links: one name per line, minus labels like "Primary Instructor:".
        names = [_ROLE_LABEL.sub("", line).strip() for line in cell.get_text("\n").splitlines()]
    names = [" ".join(n.split()) for n in names]
    return [n for n in dict.fromkeys(names) if n.lower() not in placeholders]


def _wanted(section: dict[str, Any], options: dict[str, Any]) -> bool:
    terms = [t.lower() for t in options.get("terms", [])]
    if terms and not any(t in section["term"].lower() for t in terms):
        return False
    components = [c.upper() for c in options.get("components", [])]
    if components and section["component"] not in components:
        return False
    names = [s.upper() for s in options.get("sections", [])]
    if names and section["section"] not in names:
        return False
    return True


def _as_text(sections: dict[str, dict[str, Any]]) -> str:
    lines, term = [], None
    for s in sections.values():
        if s["term"] != term:
            term = s["term"]
            lines.append(f"## {term}")
        who = ", ".join(s["instructors"]) or "(no instructor)"
        lines.append(f"{s['section']} ({s['class_number']}): {who}")
    return "\n".join(lines)


# -- comparing ------------------------------------------------------------


def compare(old: Snapshot, new: Snapshot, target: Target) -> list[Change]:
    before = (old.data or {}).get("sections", {})
    after = (new.data or {}).get("sections", {})
    old_terms = {s["term_code"]: s["term"] for s in before.values()}
    new_terms = {s["term_code"]: s["term"] for s in after.values()}
    changes: list[Change] = []

    for code, term in new_terms.items():
        if code not in old_terms:
            changes += _term_added(target, term, [s for s in after.values() if s["term_code"] == code])
    for code, term in old_terms.items():
        if code not in new_terms:
            gone = [s for s in before.values() if s["term_code"] == code]
            changes.append(
                Change(
                    type="term_removed",
                    summary=f"{target.label}: {term} no longer listed ({_count(len(gone), 'section')})",
                    before={"term": term, "sections": gone},
                )
            )

    for key, new_section in after.items():
        if new_section["term_code"] not in old_terms:
            continue  # handled by _term_added
        old_section = before.get(key)
        if old_section is None:
            changes += _section_added(target, new_section)
        else:
            change = _instructor_change(target, old_section, new_section)
            if change:
                changes.append(change)
    for key, old_section in before.items():
        if key not in after and old_section["term_code"] in new_terms:
            changes.append(
                Change(
                    type="section_removed",
                    summary=f"{_where(target, old_section)} removed",
                    before=old_section,
                )
            )
    return changes


def _where(target: Target, s: dict[str, Any]) -> str:
    return f"{target.label} {s['section']} ({s['term']})"


def _names(names: list[str]) -> str:
    return " and ".join(names)


def _count(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _assigned(target: Target, old: dict[str, Any] | None, new: dict[str, Any]) -> Change:
    return Change(
        type="instructor_assigned",
        summary=f"{_where(target, new)}: {_names(new['instructors'])} assigned",
        before=old,
        after=new,
    )


def _instructor_change(target: Target, old: dict[str, Any], new: dict[str, Any]) -> Change | None:
    was, now = old["instructors"], new["instructors"]
    if sorted(was) == sorted(now):
        return None
    if not was:
        return _assigned(target, old, new)
    if not now:
        return Change(
            type="instructor_removed",
            summary=f"{_where(target, new)}: {_names(was)} removed, no instructor now",
            before=old,
            after=new,
        )
    return Change(
        type="instructor_changed",
        summary=f"{_where(target, new)}: {_names(was)} → {_names(now)}",
        before=old,
        after=new,
    )


def _section_added(target: Target, section: dict[str, Any]) -> list[Change]:
    who = f"instructor {_names(section['instructors'])}" if section["instructors"] else "no instructor yet"
    changes = [Change(type="section_added", summary=f"{_where(target, section)} added, {who}", after=section)]
    if section["instructors"]:
        changes.append(_assigned(target, None, section))
    return changes


def _term_added(target: Target, term: str, sections: list[dict[str, Any]]) -> list[Change]:
    named = [s for s in sections if s["instructors"]]
    changes = [
        Change(
            type="term_added",
            summary=f"{target.label}: {term} sections posted ({_count(len(sections), 'section')}, {len(named)} with an instructor)",
            diff="\n".join(f"{s['section']} ({s['class_number']}): {', '.join(s['instructors']) or '(no instructor)'}" for s in sections),
            after={"term": term, "sections": sections},
        )
    ]
    changes += [_assigned(target, None, s) for s in named]
    return changes
