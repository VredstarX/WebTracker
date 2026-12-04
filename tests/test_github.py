"""github: a change is a new commit; summary from messages and changed files."""

import json

from conftest import fixture_text, make_target
from tracker.runner import check_target

SITE = "https://example-org.github.io"
REPO = "example-org/example-org.github.io"
COMMITS = f"https://api.github.com/repos/{REPO}/commits?sha=main&per_page=30"
COMPARE = f"https://api.github.com/repos/{REPO}/compare/{'b' * 40}...{'d' * 40}"
ENV = {"GITHUB_TOKEN": "test-token"}


def target(**options):
    return make_target("github", SITE, label="CMPUT 999", repo=REPO, **options)


def test_new_commits_become_one_change(web, http, store, settings):
    web.set(COMMITS, fixture_text("github_commits_v1.json"), headers={"ETag": '"c1"'})
    assert check_target(target(), store, http, settings, env=ENV).status == "baseline"
    assert web.requests[-1].headers["Authorization"] == "Bearer test-token"
    assert not any(u.endswith("robots.txt") for u in web.urls())  # API, not a web page

    web.set(COMMITS, fixture_text("github_commits_v2.json"), headers={"ETag": '"c2"'})
    web.set(COMPARE, fixture_text("github_compare.json"))
    [change] = check_target(target(), store, http, settings, env=ENV).changes
    assert change.type == "commits"
    assert change.summary == 'CMPUT 999: 2 new commits: "Add lab 5"; "Fix due date for assignment 2" (3 files)'
    assert "A content/labs/lab5.md (+40 -0)" in change.diff
    assert change.after["head"] == "d" * 40


def test_ignored_paths(web, http, store, settings):
    t = target(ignore_paths=["theme/**"])
    web.set(COMMITS, fixture_text("github_commits_v1.json"))
    check_target(t, store, http, settings, env=ENV)

    web.set(COMMITS, fixture_text("github_commits_v2.json"))
    web.set(COMPARE, fixture_text("github_compare_theme_only.json"))
    assert check_target(t, store, http, settings, env=ENV).changes == []

    # The next real commit is compared against the new head, not the old one.
    newer = json.loads(fixture_text("github_commits_v2.json"))
    newer.insert(0, {**newer[0], "sha": "e" * 40, "commit": {"message": "Post lab 6", "committer": {"date": "2026-12-05T10:00:00Z"}}})
    web.set(COMMITS, json.dumps(newer))
    web.set(
        f"https://api.github.com/repos/{REPO}/compare/{'d' * 40}...{'e' * 40}",
        json.dumps({"commits": [newer[0]], "files": [{"filename": "content/labs/lab6.md", "status": "added", "additions": 9, "deletions": 0}]}),
    )
    [change] = check_target(t, store, http, settings, env=ENV).changes
    assert change.summary == 'CMPUT 999: 1 new commit: "Post lab 6" (1 file)'


def test_304_from_github_is_no_change(web, http, store, settings):
    web.set(COMMITS, fixture_text("github_commits_v1.json"), headers={"ETag": '"c1"'})
    check_target(target(), store, http, settings, env=ENV)
    web.set(COMMITS, "", status=304)
    assert check_target(target(), store, http, settings, env=ENV).status == "unchanged"
    assert web.requests[-1].headers["If-None-Match"] == '"c1"'
