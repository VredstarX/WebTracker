"""Text helpers shared by the text kinds (html, pdf): cleanup, diff, summary."""

from __future__ import annotations

import difflib
import re

from tracker.kinds.base import Change, Snapshot

_SPACES = re.compile(r"[ \t  -​  　]+")


def normalize_lines(text: str, ignore: list[str] | None = None) -> str:
    """Collapse whitespace, drop empty lines and remove ignored patterns.

    Each `ignore` regex is removed from every line; a line left empty by that
    is dropped. So 'Last updated: .*' removes the whole line, while '\\d+ views'
    removes only the counter.
    """
    patterns = [re.compile(p) for p in ignore or []]
    out = []
    for line in text.splitlines():
        line = _SPACES.sub(" ", line).strip()
        for pattern in patterns:
            line = pattern.sub("", line).strip()
        if line:
            out.append(line)
    return "\n".join(out)


def text_changes(old: Snapshot, new: Snapshot, label: str) -> list[Change]:
    """One `content_changed` change with a unified diff and a short summary."""
    old_lines = old.text.splitlines()
    new_lines = new.text.splitlines()
    diff = "\n".join(
        difflib.unified_diff(old_lines, new_lines, "before", "after", lineterm="", n=2)
    )
    if not diff:
        return []
    return [Change(type="content_changed", summary=f"{label}: {summarize(old_lines, new_lines)}", diff=diff)]


def summarize(old_lines: list[str], new_lines: list[str]) -> str:
    """e.g. "3 lines added, 1 removed under Schedule"."""
    added = removed = 0
    first_change_at = None
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        removed += i2 - i1
        added += j2 - j1
        if first_change_at is None:
            first_change_at = j1

    def lines(n: int) -> str:
        return f"{n} line{'' if n == 1 else 's'}"

    if added and removed:
        text = f"{lines(added)} added, {removed} removed"
    elif added:
        text = f"{lines(added)} added"
    elif removed:
        text = f"{lines(removed)} removed"
    else:
        text = "content changed"

    heading = _heading_before(new_lines, first_change_at or 0)
    if heading:
        text += f" under {heading}"
    return text


def _heading_before(lines: list[str], index: int) -> str | None:
    """The nearest line at or above `index` that is a heading ("# Title")."""
    for line in reversed(lines[: index + 1]):
        if line.startswith("#"):
            return line.lstrip("#").strip()
    return None
