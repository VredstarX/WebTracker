# page-tracker

Watches a list of web pages on a schedule, notices meaningful changes, keeps a
history of them, and serves that history as a small read-only HTTP feed.

Its first job is UAlberta CMPUT courses: telling you the moment a section's
instructor goes from blank to a name, so you can email them. Nothing in it is
CMPUT-specific, though. A target is a URL, a label and a *kind* (how to read it).

It never pushes anything anywhere. Clients (like PersonalOS) pull the feed.

- [Setup](#setup)
- [Config reference](#config-reference)
- [CLI](#cli)
- [API contract (v1)](#api-contract-v1)
- [Adding a source kind](#adding-a-source-kind)
- [Politeness rules](#politeness-rules)
- [Logins](#logins)
- [Project layout](#project-layout)

## Setup

### Run it locally

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
cp tracker.example.toml tracker.toml   # then edit
cp .env.example .env                   # then fill in TRACKER_API_KEY and GITHUB_TOKEN
tracker doctor                         # config valid? targets reachable? token works?
tracker check --all                    # first run saves baselines
tracker serve                          # scheduler + API on TRACKER_HOST:TRACKER_PORT
pytest                                 # tests, no network needed
```

`tracker.toml`, `.env` and `data/` are gitignored.

### Run it next to PersonalOS (Docker Compose)

Keep the two repos side by side, not one inside the other, so PersonalOS's git never sees this one:

```text
~/projects/
  personalos/      PersonalOS repo, with compose.yml
  WebTracker/      this repo (git clone https://github.com/VredstarX/WebTracker)
```

1. In `WebTracker/`, create `tracker.toml` and `.env` as above (`chmod 600 .env`).
2. Paste the service and volume from [`compose.snippet.yml`](compose.snippet.yml) into PersonalOS's compose file.
   Its paths (`../WebTracker/...`) point out of the PersonalOS folder to this one; adjust them if your folders
   are elsewhere.
3. Make sure `TAILSCALE_IP` is set in the `.env` beside that compose file (PersonalOS probably has it already).
4. From the PersonalOS folder: `docker compose up -d --build tracker`

To update the tracker later, `git pull` in `WebTracker/`, then run step 4 again.

Data (the SQLite database) lives in the `tracker-data` volume. The config is mounted read-only; restart the
container after editing it (`docker compose restart tracker`).

**Port to bind.** The API listens on port 8765 inside the container. The Compose snippet publishes it only on
`TAILSCALE_IP:8765` (change with `TRACKER_PORT`), so you can reach it from your PC and MacBook over Tailscale and
nobody else can. PersonalOS, running in the same Compose project, can also call it as `http://tracker:8765`
without going through Tailscale at all.

Run CLI commands inside the container:

```sh
docker compose exec tracker tracker list
docker compose exec tracker tracker check cmput-174
docker compose exec tracker tracker doctor
```

## Config reference

TOML, read with Python's built-in `tomllib`. See [`tracker.example.toml`](tracker.example.toml) for a full,
commented example. Durations are a number plus `s`, `m`, `h` or `d`: `"30m"`, `"1h"`, `"2d"`.

### `[tracker]`

| Key | Default | Meaning |
| --- | --- | --- |
| `timezone` | `"America/Edmonton"` | Local time for season dates and the CLI |
| `default_interval` | `"24h"` | How often a target is checked when no season applies |
| `host_delay` | `"5s"` | Pause between two requests to the same host |
| `timeout` | `"30s"` | Per-request timeout |
| `user_agent` | `"page-tracker/0.1 (personal change monitor)"` | Sent with every request; keep personal info out |

### `[[seasons]]`

Date ranges with their own interval, e.g. hourly during registration.

| Key | Meaning |
| --- | --- |
| `name` | Name targets can refer to |
| `start`, `end` | Dates, inclusive, local time (`2027-03-15`) |
| `interval` | Interval while the season is on |

How a target's interval is picked at any moment:

1. If today is inside one or more of the target's seasons, the shortest of those intervals.
2. Otherwise the target's own `interval`, else `default_interval`.

A target follows every season unless it sets `seasons = ["name", ...]` (or `seasons = []` for none).
After repeated errors a target waits longer between tries (doubling, capped at 24 hours or its own
interval if that is longer).

### `[catalogue]`: course sections

Expands into one `class_schedule` target per course. This is the part you edit each year.

| Key | Default | Meaning |
| --- | --- | --- |
| `subject` | (required) | Subject code, e.g. `"cmput"` |
| `courses` | `[]` | Course numbers, e.g. `[174, 201, 301]` |
| `url_template` | `https://apps.ualberta.ca/catalogue/course/{subject}/{number}` | Page per course |
| `terms` | `[]` (all) | Only terms whose name contains one of these, e.g. `["Fall", "Winter"]` |
| `components` | `[]` (all) | Only these section types, e.g. `["LECTURE"]` (labs rarely list an instructor) |
| `sections` | `[]` (all) | Only these sections, e.g. `["LECTURE A1"]` |
| `placeholders` | `["", "TBA", "TBD", "Waiting", "Staff", "To be announced"]` | Instructor values meaning "nobody yet" (case-insensitive) |
| `interval`, `seasons` | | As for any target |

Each generated target has id `cmput-174`, label `CMPUT 174`. To give one course different settings, leave it
out of `courses` and write it as its own `[[targets]]` entry with `kind = "class_schedule"`.

### `[[targets]]`

Every target has:

| Key | Meaning |
| --- | --- |
| `id` | Stable slug (lowercase letters, digits, `-`, `_`). Changing it starts a new history. |
| `label` | Shown in summaries, e.g. `"CMPUT 301"` |
| `url` | The page (for `github`, the site; the repo is set separately) |
| `kind` | `html`, `pdf`, `github` or `class_schedule` |
| `interval` | Optional, overrides `default_interval` |
| `seasons` | Optional, which seasons apply (default: all) |

Kind-specific keys:

| Kind | Key | Meaning |
| --- | --- | --- |
| `html` | `selector` | CSS selector for the main content (default `main`, else `body`) |
| `html` | `remove` | CSS selectors to drop first (scripts, nav, header, footer, forms always go) |
| `html`, `pdf` | `ignore` | Regexes removed from each line; a line left empty is dropped. Use for dates, counters, "last updated" |
| `github` | `repo` | `"owner/name"` of the repo that builds the site (required) |
| `github` | `branch` | Branch to watch (default `main`) |
| `github` | `ignore_paths` | Glob patterns; commits that only touch these don't count, e.g. `["theme/**", "*.css"]` |
| `class_schedule` | `terms`, `components`, `sections`, `placeholders` | As in `[catalogue]` |

### Environment (`.env`)

| Variable | Meaning |
| --- | --- |
| `TRACKER_API_KEY` | Required for `serve`. Clients send it as `X-API-Key`. |
| `GITHUB_TOKEN` | Read-only token for the `github` kind. Without it GitHub allows 60 requests/hour. |
| `TRACKER_CONFIG` | Config path (default `tracker.toml`) |
| `TRACKER_DB` | Database path (default `data/tracker.db`) |
| `TRACKER_HOST`, `TRACKER_PORT` | Where `tracker serve` listens (default `127.0.0.1:8765`) |

## CLI

| Command | What it does |
| --- | --- |
| `tracker check <id>` | Check one target now, store the result, print any changes with their diff |
| `tracker check --all` | The same for every target |
| `tracker list` | Every target: kind, status, interval, last and next check, last error. Warns about any login wall |
| `tracker doctor` | Config valid, API key set, GitHub token works, each target reachable (and each GitHub repo really publishes its site). Stores nothing |
| `tracker serve` | Scheduler plus API. Checks due targets every minute, a few at a time |

The first successful check of a target saves a baseline and reports no change.

## API contract (v1)

This is what PersonalOS codes against. Fields may be added within v1; nothing is removed or renamed.

- Every route except `/v1/health` needs the header `X-API-Key: <TRACKER_API_KEY>`; a missing or wrong key is `401`.
- Times are UTC, ISO 8601, ending in `Z`.
- Errors are `{"detail": "..."}`.

### `GET /v1/changes?since=<cursor>&limit=<n>`

Changes after the cursor, **oldest first**, without diffs. `limit` is 1 to 200 (default 50). Leave `since` out
to start from the beginning.

```json
{
  "changes": [
    {
      "id": "1042",
      "target_id": "cmput-174",
      "label": "CMPUT 174",
      "url": "https://apps.ualberta.ca/catalogue/course/cmput/174",
      "type": "instructor_assigned",
      "detected_at": "2027-03-20T15:02:11Z",
      "summary": "CMPUT 174 LECTURE F20B (Winter Term 2027): Jane Doe assigned",
      "before": {"term": "Winter Term 2027", "term_code": "1980", "section": "LECTURE F20B",
                 "component": "LECTURE", "class_number": "82837", "instructors": []},
      "after":  {"term": "Winter Term 2027", "term_code": "1980", "section": "LECTURE F20B",
                 "component": "LECTURE", "class_number": "82837", "instructors": ["Jane Doe"]},
      "has_diff": false
    }
  ],
  "next_cursor": "1042",
  "has_more": false
}
```

**Cursor rules.** Treat cursors as opaque strings. Store `next_cursor` only after you have saved the page's
changes, then ask again with it while `has_more` is true. When nothing is new you get an empty list and your own
cursor back. Change ids only ever grow and are never reused, so resuming from a stored cursor after any downtime
loses nothing and repeats nothing. A cursor that isn't one we gave out is `400`.

A collector every ~15 minutes:

```python
cursor = load_cursor()            # None the first time
while True:
    page = get("/v1/changes", params={"since": cursor, "limit": 200})
    save_notifications(page["changes"])
    cursor = page["next_cursor"]
    save_cursor(cursor)
    if not page["has_more"]:
        break
```

### `GET /v1/changes/{id}`

The same object plus `"diff"`: a unified diff for text kinds, a commit and file list for `github`, a section list
for `term_added`, or `null`. Unknown id: `404`.

### `GET /v1/targets`

```json
{
  "targets": [
    {
      "id": "cmput301-site",
      "label": "CMPUT 301",
      "url": "https://ualberta-cmput301.github.io",
      "kind": "github",
      "status": "ok",
      "interval_seconds": 86400,
      "last_checked_at": "2026-12-04T13:00:02Z",
      "last_success_at": "2026-12-04T13:00:02Z",
      "last_changed_at": "2026-11-28T19:41:55Z",
      "next_check_at": "2026-12-05T13:00:02Z",
      "last_error": null
    }
  ]
}
```

`status` is `new` (never checked), `ok`, `error` (see `last_error`) or `login_needed`.

### `GET /v1/health`

No key needed: `{"status": "ok", "version": "0.1.0", "scheduler_running": true}`.

### Change types

| `type` | Kind | `before` / `after` | Example summary |
| --- | --- | --- | --- |
| `instructor_assigned` | class_schedule | section, `instructors` empty then named (`before` is null for a brand-new section) | CMPUT 174 LECTURE F20B (Winter Term 2027): Jane Doe assigned |
| `instructor_changed` | class_schedule | section with old / new names | CMPUT 174 LECTURE B1 (Winter Term 2027): Jane Doe → John Roe |
| `instructor_removed` | class_schedule | section with names / empty | CMPUT 174 LECTURE B1 (Winter Term 2027): Jane Doe removed, no instructor now |
| `section_added` | class_schedule | `after` = section | CMPUT 174 LAB H07 (Winter Term 2027) added, no instructor yet |
| `section_removed` | class_schedule | `before` = section | CMPUT 174 LAB H07 (Winter Term 2027) removed |
| `term_added` | class_schedule | `after` = `{term, sections}` | CMPUT 174: Fall Term 2027 sections posted (12 sections, 2 with an instructor) |
| `term_removed` | class_schedule | `before` = `{term, sections}` | CMPUT 174: Fall Term 2026 no longer listed (40 sections) |
| `commits` | github | `{head}` / `{head, commits, files}` | CMPUT 301: 2 new commits: "Add lab 5"; "Fix due date" (3 files) |
| `content_changed` | html, pdf | null | CMPUT 401: 3 lines added, 1 removed under Schedule |
| `login_needed` | any | null | CMPUT 174: login needed to see this page's details |

Notes:

- A new term appears as one `term_added` rather than a flood of `section_added`; any section in it that already
  has an instructor also gets its own `instructor_assigned`, so nothing assigned is missed.
- A section that appears inside a known term already named gives `section_added` plus `instructor_assigned`.
- Only names and sections are compared on catalogue pages; capacity, times and rooms changing is not a change.
- `instructor_assigned` is the one to highlight.

## Adding a source kind

1. Create `src/tracker/kinds/<name>.py` with a `fetch(target, ctx) -> Snapshot` function. Use `ctx.http.get(...)`
   for every request (it handles robots.txt, spacing, retries and conditional requests; pass
   `etag=ctx.previous.etag` to get a 304 when nothing changed). Put normalized text in `Snapshot.text` and, for
   field-by-field comparisons, structured data in `Snapshot.data`.
2. Optional: `compare(old, new, target) -> list[Change]` for typed changes. Without it you get the shared text
   diff (`content_changed`).
3. Optional: `validate(target)` to check the kind's options at load time (raise `ConfigError`), and
   `doctor(target, ctx) -> str` for `tracker doctor`.
4. Add one line to `KINDS` in `src/tracker/kinds/__init__.py`.
5. Add a saved page under `tests/fixtures/` and a test. Tests never use the network: see `FakeWeb` in
   `tests/conftest.py`.

No other module needs to change.

## Politeness rules

- robots.txt is read for each host (cached a day) and respected. The GitHub REST API is the exception: it is an
  API for programs, and its robots.txt is aimed at crawlers.
- The User-Agent names the tool and nothing about you.
- ETag / If-Modified-Since on every repeat fetch; a 304 counts as "no change".
- One request at a time for the whole tracker, at least `host_delay` apart per host, a timeout on everything,
  and two retries with backoff on 429 / 5xx (honouring `Retry-After`, up to 2 minutes).
- On startup, only targets whose last check is older than their interval run, oldest first, at most five per
  minute.
- A page that redirects to a login is an error on that target, not a change (except on catalogue pages; see
  below).

## Logins

Today the catalogue shows instructors without logging in, so the tracker never logs in.

If that changes, the tracker notices: a catalogue page whose instructor column asks you to log in, or that
redirects to the UAlberta login, puts the target in status `login_needed`. A single `login_needed` change goes to
the feed (so PersonalOS shows it), `tracker list` and the server log print a warning, and the target keeps being
checked at its normal pace. When the page is public again it goes back to `ok`, and anything assigned in between is
reported then, because comparisons resume from the last good snapshot.

The planned login (not built yet): a `tracker login` command that starts Chromium with a persistent profile in a
throwaway virtual display on the home server, reachable as a noVNC tab on the Tailscale address only while you log
in yourself (with MFA on your phone). The tracker would then reuse that session headlessly, at most hourly, one page
load per check. The profile folder will be treated as a secret (gitignored, mode 0700). Setting `login = true` today
is a config error that says so.

## Project layout

```text
src/tracker/
  config.py        load + validate the TOML config
  schedule.py      which interval applies now; error backoff
  http.py          the polite HTTP client
  db.py            SQLite schema and queries
  detect.py        text cleanup, diffs and summaries
  runner.py        check one target: fetch, compare, store
  scheduler.py     background loop and startup catch-up
  api.py           FastAPI routes (/v1)
  cli.py           tracker check | list | doctor | serve
  kinds/           one module per source kind, plus base.py and login.py
tests/             pytest, with saved pages in tests/fixtures/
```
