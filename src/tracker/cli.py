"""Command line: `tracker check|list|doctor|serve`."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from tracker.config import Config, ConfigError, load_config
from tracker.db import Store, parse_iso
from tracker.http import FetchError, PoliteClient
from tracker.kinds import KINDS
from tracker.kinds.base import FetchContext, LoginNeeded
from tracker.runner import check_target
from tracker.schedule import interval_for
from tracker.scheduler import Tracker


def main(argv: list[str] | None = None) -> int:
    load_dotenv(Path(".env"))
    parser = argparse.ArgumentParser(prog="tracker", description="Watch pages and serve their changes.")
    parser.add_argument("--config", default=os.environ.get("TRACKER_CONFIG", "tracker.toml"))
    parser.add_argument("--db", default=os.environ.get("TRACKER_DB", "data/tracker.db"))
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="check a target now and print what changed")
    check.add_argument("target", nargs="?", help="target id (see `tracker list`)")
    check.add_argument("--all", action="store_true", help="check every target")

    sub.add_parser("list", help="show targets and their last check")
    sub.add_parser("doctor", help="check config, reachability and the GitHub token")

    serve = sub.add_parser("serve", help="run the scheduler and the HTTP API")
    serve.add_argument("--host", default=os.environ.get("TRACKER_HOST", "127.0.0.1"))
    serve.add_argument("--port", type=int, default=int(os.environ.get("TRACKER_PORT", "8765")))

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("apscheduler").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2

    if args.command == "check":
        if not args.all and not args.target:
            parser.error("give a target id or --all")
        return cmd_check(config, args.db, None if args.all else args.target)
    if args.command == "list":
        return cmd_list(config, args.db)
    if args.command == "doctor":
        return cmd_doctor(config)
    if args.command == "serve":
        return cmd_serve(config, args.db, args.host, args.port)
    return 2


# -- commands ---------------------------------------------------------------


def cmd_check(config: Config, db: str, target_id: str | None) -> int:
    try:
        targets = [config.target(target_id)] if target_id else config.targets
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    store, http = Store(db), PoliteClient(config.settings)
    failed = False
    try:
        for target in targets:
            result = check_target(target, store, http, config.settings)
            print(f"== {target.id} ({target.label}): {result.status}")
            if result.status == "baseline":
                print("   first check: saved as the baseline (not a change)")
            if result.status == "login_needed":
                print(f"   WARNING: login needed: {result.error}")
            if result.error and result.status == "error":
                print(f"   error: {result.error}")
                failed = True
            for change in result.changes:
                print(f"   [{change.type}] {change.summary}")
                if change.diff:
                    print("   " + change.diff.replace("\n", "\n   "))
    finally:
        http.close()
        store.close()
    return 1 if failed else 0


def cmd_list(config: Config, db: str) -> int:
    store = Store(db)
    tracker = Tracker(config, store, http=None)  # type: ignore[arg-type]
    now = datetime.now(timezone.utc)
    tz = config.settings.timezone
    states = store.states()
    rows = [("ID", "KIND", "STATUS", "EVERY", "LAST CHECK", "NEXT CHECK", "LAST ERROR")]
    warnings = []
    for target in config.targets:
        state = states.get(target.id)
        next_at = tracker.next_check(target, now)
        status = state.status if state else "new"
        if status == "login_needed":
            warnings.append(f"WARNING: {target.label} needs a login: {state.last_error}")
        rows.append(
            (
                target.id,
                target.kind,
                status,
                _human(interval_for(target, config, now).total_seconds()),
                _local(parse_iso(state.last_checked_at) if state else None, tz),
                _local(next_at, tz) if next_at else "now",
                (state.last_error or "")[:60] if state else "",
            )
        )
    widths = [max(len(str(r[i])) for r in rows) for i in range(len(rows[0]))]
    for row in rows:
        print("  ".join(str(v).ljust(w) for v, w in zip(row, widths)).rstrip())
    for warning in warnings:
        print(warning)
    store.close()
    return 0


def cmd_doctor(config: Config) -> int:
    problems = 0
    print(f"config OK: {len(config.targets)} targets, {len(config.seasons)} seasons")

    if not os.environ.get("TRACKER_API_KEY"):
        print("PROBLEM: TRACKER_API_KEY is not set (the API won't start without it)")
        problems += 1
    else:
        print("TRACKER_API_KEY is set")

    http = PoliteClient(config.settings)
    try:
        if any(t.kind == "github" for t in config.targets):
            problems += _doctor_github_token(http)
        for target in config.targets:
            line = _doctor_target(target, http, config)
            print(f"{target.id}: {line}")
            if line.startswith(("PROBLEM", "WARNING")):
                problems += 1
    finally:
        http.close()
    print("all good" if not problems else f"{problems} problem(s) found")
    return 1 if problems else 0


def _doctor_github_token(http: PoliteClient) -> int:
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        print("WARNING: GITHUB_TOKEN is not set; GitHub allows only 60 requests an hour without it")
        return 1
    try:
        response = http.get(
            "https://api.github.com/rate_limit",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
            check_robots=False,
        )
        limit = json.loads(response.text)["resources"]["core"]["limit"]
        print(f"GITHUB_TOKEN works ({limit} requests/hour)")
        return 0
    except FetchError as exc:
        print(f"PROBLEM: GITHUB_TOKEN was refused: {exc}")
        return 1


def _doctor_target(target, http: PoliteClient, config: Config) -> str:
    kind = KINDS[target.kind]
    ctx = FetchContext(http=http, settings=config.settings)
    try:
        if hasattr(kind, "doctor"):
            return "OK, " + kind.doctor(target, ctx)
        snapshot = kind.fetch(target, ctx)
    except LoginNeeded as exc:
        return f"WARNING: login needed: {exc}"
    except Exception as exc:
        return f"PROBLEM: {type(exc).__name__}: {exc}"
    if target.kind == "class_schedule":
        sections = snapshot.data["sections"].values()
        named = sum(1 for s in sections if s["instructors"])
        return f"OK, {len(sections)} sections, {named} with an instructor"
    return f"OK, {len(snapshot.text.splitlines())} lines of text"


def cmd_serve(config: Config, db: str, host: str, port: int) -> int:
    import uvicorn

    from tracker.api import create_app
    from tracker.scheduler import start_scheduler

    api_key = os.environ.get("TRACKER_API_KEY", "")
    if not api_key:
        print("TRACKER_API_KEY is not set; refusing to serve without a key", file=sys.stderr)
        return 2
    store, http = Store(db), PoliteClient(config.settings)
    tracker = Tracker(config, store, http)
    scheduler = start_scheduler(tracker)
    app = create_app(tracker, api_key, scheduler_running=lambda: scheduler.running)
    try:
        uvicorn.run(app, host=host, port=port, log_level="info")
    finally:
        scheduler.shutdown(wait=True)
        http.close()
        store.close()
    return 0


# -- helpers ----------------------------------------------------------------


def load_dotenv(path: Path) -> None:
    """Read KEY=value lines from .env into the environment (real env vars win)."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def _local(moment: datetime | None, tz) -> str:
    return moment.astimezone(tz).strftime("%Y-%m-%d %H:%M") if moment else "never"


def _human(seconds: float) -> str:
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size and seconds % size == 0:
            return f"{int(seconds // size)}{unit}"
    return f"{int(seconds)}s"


if __name__ == "__main__":
    sys.exit(main())
