"""`pdf`: a PDF document, compared by its text (not its bytes).

Options:
    ignore = ['Last updated:.*']  regexes removed from each line
"""

from __future__ import annotations

import io

from pypdf import PdfReader

from tracker.config import ConfigError, Target
from tracker.detect import normalize_lines
from tracker.kinds.base import FetchContext, Snapshot
from tracker.kinds.login import check_not_login_page


def validate(target: Target) -> None:
    if not isinstance(target.options.get("ignore", []), list):
        raise ConfigError("ignore must be a list")


def fetch(target: Target, ctx: FetchContext) -> Snapshot:
    previous = ctx.previous
    doc = ctx.http.get(
        target.url,
        etag=previous.etag if previous else None,
        last_modified=previous.last_modified if previous else None,
    )
    check_not_login_page(target, doc.url)
    if not doc.content.startswith(b"%PDF"):
        raise ValueError(f"{doc.url} did not return a PDF (Content-Type {doc.headers.get('Content-Type')})")
    text = pdf_text(doc.content, ignore=target.options.get("ignore", []))
    return Snapshot(text=text, etag=doc.etag, last_modified=doc.last_modified)


def pdf_text(content: bytes, ignore: list[str] = ()) -> str:
    reader = PdfReader(io.BytesIO(content))
    pages = [page.extract_text() or "" for page in reader.pages]
    return normalize_lines("\n".join(pages), list(ignore))
