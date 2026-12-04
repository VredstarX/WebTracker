"""Check one target: fetch it, compare with the last snapshot, store the result."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Mapping

from tracker.config import Settings, Target
from tracker.db import Store, TargetState, utc_iso
from tracker.detect import text_changes
from tracker.http import FetchError, NotModified, PoliteClient
from tracker.kinds import KINDS
from tracker.kinds.base import Change, FetchContext, LoginNeeded

log = logging.getLogger("tracker")


@dataclass
class CheckResult:
    target_id: str
    status: str  # ok | baseline | unchanged | error | login_needed
    changes: list[Change] = field(default_factory=list)
    error: str | None = None


def check_target(
    target: Target,
    store: Store,
    http: PoliteClient,
    settings: Settings,
    *,
    now: datetime | None = None,
    env: Mapping[str, str] | None = None,
) -> CheckResult:
    now = now or datetime.now(timezone.utc)
    kind = KINDS[target.kind]
    previous = store.snapshot(target.id)
    state = replace(store.state(target.id), last_checked_at=utc_iso(now))
    ctx = FetchContext(http=http, settings=settings, previous=previous, env=env or os.environ)

    def ok() -> None:
        state.status, state.last_error, state.error_count = "ok", None, 0
        state.last_success_at = utc_iso(now)

    try:
        snapshot = kind.fetch(target, ctx)
    except NotModified:
        ok()
        store.record(state, now=now)
        return CheckResult(target.id, "unchanged")
    except LoginNeeded as exc:
        return _login_needed(target, store, state, str(exc), now)
    except Exception as exc:  # any failure is an error on this target, never a change
        state.status = "error"
        state.last_error = str(exc) if isinstance(exc, FetchError) else f"{type(exc).__name__}: {exc}"
        state.error_count += 1
        log.warning("%s: check failed: %s", target.id, state.last_error)
        store.record(state, now=now)
        return CheckResult(target.id, "error", error=state.last_error)

    ok()
    if previous is None:
        # First successful fetch: remember it, but it is not a change.
        store.record(state, snapshot=snapshot, now=now)
        return CheckResult(target.id, "baseline")

    changes: list[Change] = []
    if snapshot.content_hash != previous.content_hash:
        compare = getattr(kind, "compare", None)
        if compare is not None:
            changes = compare(previous, snapshot, target)
        else:
            changes = text_changes(previous, snapshot, target.label)
    if changes:
        state.last_changed_at = utc_iso(now)
        for change in changes:
            log.info("%s: %s", target.id, change.summary)
    store.record(state, snapshot=snapshot, changes=changes, label=target.label, url=target.url, now=now)
    return CheckResult(target.id, "ok" if changes else "unchanged", changes=changes)


def _login_needed(target: Target, store: Store, state: TargetState, message: str, now: datetime) -> CheckResult:
    """Report a login wall once. The target keeps being checked at its normal pace,
    so it recovers by itself if the page goes public again."""
    changes = []
    if state.status != "login_needed":
        changes.append(
            Change(
                type="login_needed",
                summary=f"{target.label}: login needed to see this page's details",
                diff=message,
            )
        )
        state.last_changed_at = utc_iso(now)
    log.warning("%s: LOGIN NEEDED: %s", target.id, message)
    state.status, state.last_error, state.error_count = "login_needed", message, 0
    store.record(state, changes=changes, label=target.label, url=target.url, now=now)
    return CheckResult(target.id, "login_needed", changes=changes, error=message)
