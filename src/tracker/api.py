"""The read-only HTTP API (v1). This is the contract PersonalOS codes against;
the JSON shapes are documented in the README. Change them only in a new version.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any, Callable

from fastapi import Depends, FastAPI, Header, HTTPException, Query

from tracker import __version__
from tracker.db import StoredChange, utc_iso
from tracker.scheduler import Tracker
from tracker.schedule import interval_for

MAX_LIMIT = 200


def create_app(
    tracker: Tracker, api_key: str, scheduler_running: Callable[[], bool] = lambda: False
) -> FastAPI:
    if not api_key:
        raise ValueError("TRACKER_API_KEY is empty; set it in .env")

    app = FastAPI(title="page-tracker", version=__version__, docs_url=None, redoc_url=None)
    store = tracker.store

    def require_key(x_api_key: str = Header(default="")) -> None:
        if not secrets.compare_digest(x_api_key.encode(), api_key.encode()):
            raise HTTPException(status_code=401, detail="missing or wrong X-API-Key")

    @app.get("/v1/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "version": __version__, "scheduler_running": scheduler_running()}

    @app.get("/v1/changes", dependencies=[Depends(require_key)])
    def list_changes(
        since: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=MAX_LIMIT),
    ) -> dict[str, Any]:
        after = _parse_cursor(since)
        # One extra row tells us whether there is more after this page.
        rows = store.changes_after(after, limit + 1)
        page = rows[:limit]
        return {
            "changes": [_change_json(c) for c in page],
            "next_cursor": str(page[-1].id) if page else (since or "0"),
            "has_more": len(rows) > limit,
        }

    @app.get("/v1/changes/{change_id}", dependencies=[Depends(require_key)])
    def get_change(change_id: int) -> dict[str, Any]:
        change = store.change(change_id)
        if change is None:
            raise HTTPException(status_code=404, detail="no such change")
        return _change_json(change, with_diff=True)

    @app.get("/v1/targets", dependencies=[Depends(require_key)])
    def list_targets() -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        states = store.states()
        out = []
        for target in tracker.config.targets:
            state = states.get(target.id)
            next_at = tracker.next_check(target, now)
            out.append(
                {
                    "id": target.id,
                    "label": target.label,
                    "url": target.url,
                    "kind": target.kind,
                    "status": state.status if state else "new",
                    "interval_seconds": int(interval_for(target, tracker.config, now).total_seconds()),
                    "last_checked_at": state.last_checked_at if state else None,
                    "last_success_at": state.last_success_at if state else None,
                    "last_changed_at": state.last_changed_at if state else None,
                    "next_check_at": utc_iso(next_at) if next_at else utc_iso(now),
                    "last_error": state.last_error if state else None,
                }
            )
        return {"targets": out}

    return app


def _parse_cursor(since: str | None) -> int:
    if since in (None, ""):
        return 0
    if not since.isdigit():
        raise HTTPException(status_code=400, detail="bad cursor: pass back a next_cursor value unchanged")
    return int(since)


def _change_json(change: StoredChange, with_diff: bool = False) -> dict[str, Any]:
    out = {
        "id": str(change.id),
        "target_id": change.target_id,
        "label": change.label,
        "url": change.url,
        "type": change.type,
        "detected_at": change.detected_at,
        "summary": change.summary,
        "before": change.before,
        "after": change.after,
        "has_diff": bool(change.diff),
    }
    if with_diff:
        out["diff"] = change.diff
    return out
