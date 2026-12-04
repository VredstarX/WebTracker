"""`github`: a site built from a GitHub repo (e.g. GitHub Pages). A change is a new commit.

Options:
    repo         = "owner/name"    the repo behind the site (required)
    branch       = "main"          branch to watch (default: main)
    ignore_paths = ["theme/**"]    commits that only touch these paths don't count

Uses the GitHub REST API with the token in GITHUB_TOKEN (read-only is enough).
robots.txt is not checked here: the REST API is meant for programs, and its
robots.txt only addresses web crawlers.
"""

from __future__ import annotations

import fnmatch
import json
from typing import Any

from tracker.config import ConfigError, Target
from tracker.http import FetchError
from tracker.kinds.base import Change, FetchContext, Snapshot

API = "https://api.github.com"
KEEP_COMMITS = 30


def validate(target: Target) -> None:
    repo = target.options.get("repo", "")
    if not isinstance(repo, str) or repo.count("/") != 1:
        raise ConfigError("github targets need repo = \"owner/name\"")
    if not isinstance(target.options.get("ignore_paths", []), list):
        raise ConfigError("ignore_paths must be a list")


def _headers(ctx: FetchContext) -> dict[str, str]:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    token = ctx.env.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _get_json(ctx: FetchContext, url: str, **kwargs: Any) -> tuple[Any, Any]:
    response = ctx.http.get(url, headers=_headers(ctx), check_robots=False, **kwargs)
    return response.headers, json.loads(response.text)


def fetch(target: Target, ctx: FetchContext) -> Snapshot:
    repo = target.options["repo"]
    branch = target.options.get("branch", "main")
    previous = ctx.previous
    headers, commits = _get_json(
        ctx,
        f"{API}/repos/{repo}/commits?sha={branch}&per_page={KEEP_COMMITS}",
        etag=previous.etag if previous else None,
    )
    recent = [_commit_info(c) for c in commits]
    if not recent:
        raise FetchError(f"{repo}@{branch} has no commits")
    data: dict[str, Any] = {"repo": repo, "branch": branch, "head": recent[0]["sha"], "commits": recent}

    old_head = (previous.data or {}).get("head") if previous else None
    if old_head and old_head != data["head"]:
        data.update(_whats_new(ctx, repo, old_head, data["head"], recent))

    text = "\n".join(f"{c['sha'][:7]} {c['date'][:10]} {c['message']}" for c in recent)
    return Snapshot(text=text, data=data, etag=headers.get("ETag"))


def _commit_info(raw: dict[str, Any]) -> dict[str, str]:
    commit = raw.get("commit", {})
    return {
        "sha": raw["sha"],
        "message": (commit.get("message") or "").splitlines()[0] if commit.get("message") else "",
        "date": (commit.get("committer") or commit.get("author") or {}).get("date", ""),
        "url": raw.get("html_url", ""),
    }


def _whats_new(ctx: FetchContext, repo: str, old: str, new: str, recent: list[dict]) -> dict[str, Any]:
    """New commits and changed files between two heads (one extra request)."""
    try:
        _, cmp = _get_json(ctx, f"{API}/repos/{repo}/compare/{old}...{new}")
        return {
            "new_commits": [_commit_info(c) for c in cmp.get("commits", [])],
            "files": [
                {"path": f["filename"], "status": f.get("status", ""), "additions": f.get("additions", 0), "deletions": f.get("deletions", 0)}
                for f in cmp.get("files", [])
            ],
        }
    except FetchError:
        # History was rewritten or the compare is too big: fall back to the list.
        newer = []
        for commit in recent:
            if commit["sha"] == old:
                break
            newer.append(commit)
        return {"new_commits": list(reversed(newer)), "files": None}


def compare(old: Snapshot, new: Snapshot, target: Target) -> list[Change]:
    old_data, new_data = old.data or {}, new.data or {}
    if old_data.get("head") == new_data.get("head"):
        return []
    commits = new_data.get("new_commits") or []
    files = new_data.get("files")
    ignore = target.options.get("ignore_paths", [])
    if files is not None and ignore:
        files = [f for f in files if not any(fnmatch.fnmatch(f["path"], pattern) for pattern in ignore)]
        if not files:
            return []  # every changed file is ignored

    count = len(commits) or 1
    messages = [f'"{c["message"]}"' for c in commits[-3:]]
    summary = f"{target.label}: {count} new commit{'s' if count != 1 else ''}"
    if messages:
        summary += ": " + "; ".join(messages)
        if len(commits) > 3:
            summary += f" and {len(commits) - 3} more"
    if files is not None:
        summary += f" ({len(files)} file{'s' if len(files) != 1 else ''})"

    lines = [f"{c['sha'][:7]} {c['date'][:10]} {c['message']}" for c in commits]
    if files:
        lines += ["", "Files:"] + [f"  {f['status'][:1].upper()} {f['path']} (+{f['additions']} -{f['deletions']})" for f in files]
    return [
        Change(
            type="commits",
            summary=summary,
            diff="\n".join(lines),
            before={"head": old_data.get("head")},
            after={"head": new_data.get("head"), "commits": commits, "files": files},
        )
    ]


def doctor(target: Target, ctx: FetchContext) -> str:
    repo = target.options["repo"]
    _, info = _get_json(ctx, f"{API}/repos/{repo}")
    notes = [f"repo {info['full_name']} found"]
    branch = target.options.get("branch", "main")
    if branch != info.get("default_branch"):
        notes.append(f"note: watching {branch}, default branch is {info.get('default_branch')}")
    try:
        _, pages = _get_json(ctx, f"{API}/repos/{repo}/pages")
        site = pages.get("html_url", "").rstrip("/")
        if site and not target.url.rstrip("/").startswith(site):
            notes.append(f"WARNING: repo publishes {site}, not {target.url}")
        else:
            notes.append(f"publishes {site}")
    except FetchError:
        notes.append("could not confirm its Pages URL (needs a token, or Pages is off)")
    return "; ".join(notes)
