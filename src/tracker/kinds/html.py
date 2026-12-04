"""`html`: a web page, reduced to its main text.

Options:
    selector = "main"        CSS selector for the main content (default: main, else body)
    remove   = [".sidebar"]  extra CSS selectors to drop before reading the text
    ignore   = ['\\d+ views'] regexes removed from each line (noise such as dates, counters)
"""

from __future__ import annotations

import re

from bs4 import BeautifulSoup

from tracker.config import ConfigError, Target
from tracker.detect import normalize_lines
from tracker.kinds.base import FetchContext, Snapshot
from tracker.kinds.login import check_not_login_page

# Never part of "the content".
ALWAYS_REMOVE = ["script", "style", "noscript", "template", "svg", "iframe", "nav", "header", "footer", "form"]


def validate(target: Target) -> None:
    for key in ("remove", "ignore"):
        if not isinstance(target.options.get(key, []), list):
            raise ConfigError(f"{key} must be a list")


def fetch(target: Target, ctx: FetchContext) -> Snapshot:
    previous = ctx.previous
    page = ctx.http.get(
        target.url,
        etag=previous.etag if previous else None,
        last_modified=previous.last_modified if previous else None,
    )
    check_not_login_page(target, page.url)
    text = page_text(
        page.text,
        selector=target.options.get("selector"),
        remove=target.options.get("remove", []),
        ignore=target.options.get("ignore", []),
    )
    return Snapshot(text=text, etag=page.etag, last_modified=page.last_modified)


def page_text(html: str, selector: str | None = None, remove: list[str] = (), ignore: list[str] = ()) -> str:
    soup = BeautifulSoup(html, "lxml")
    if selector:
        root = soup.select_one(selector)
        if root is None:
            raise ValueError(f"selector {selector!r} matched nothing")
    else:
        root = soup.find("main") or soup.body or soup

    for name in ALWAYS_REMOVE:
        for tag in root.find_all(name):
            tag.decompose()
    for css in remove:
        for tag in root.select(css):
            tag.decompose()

    # Line breaks in the HTML source are just spaces (except inside <pre>).
    for string in root.find_all(string=True):
        if "\n" in string and string.find_parent("pre") is None:
            string.replace_with(re.sub(r"\s+", " ", string))

    # Mark headings so diffs can say "under Schedule".
    for level in range(1, 7):
        for tag in root.find_all(f"h{level}"):
            tag.string = "#" * level + " " + tag.get_text(" ", strip=True)
    # Line breaks after block elements, " | " between table cells; inline
    # elements (links, bold) stay on their line.
    for tag in root.find_all(BLOCKS):
        tag.append("\n")
    for tag in root.find_all(["td", "th"]):
        tag.append(" | ")
    for tag in root.find_all("br"):
        tag.replace_with("\n")
    text = root.get_text()
    text = "\n".join(line.strip().removesuffix("|").strip() for line in text.splitlines())
    return normalize_lines(text, list(ignore))


BLOCKS = [
    "p", "div", "section", "article", "aside", "li", "ul", "ol", "dl", "dt", "dd",
    "tr", "table", "pre", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6", "hr",
]
