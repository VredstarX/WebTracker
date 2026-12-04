"""Startup catch-up: overdue targets run, oldest first, a few per tick."""

from datetime import datetime, timedelta, timezone

from tracker.config import parse_config
from tracker.db import TargetState, utc_iso
from tracker.scheduler import Tracker

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


def make(store, n=8):
    config = parse_config(
        {"targets": [{"id": f"t{i}", "label": f"T{i}", "url": f"https://x/{i}", "kind": "html"} for i in range(n)]}
    )
    return Tracker(config, store, http=None)


def checked(store, target_id, ago):
    store.record(TargetState(target_id=target_id, status="ok", last_checked_at=utc_iso(NOW - ago)), now=NOW)


def test_only_overdue_targets_are_due_oldest_first(store):
    tracker = make(store, n=4)
    checked(store, "t0", timedelta(hours=2))   # not due (daily)
    checked(store, "t1", timedelta(hours=30))  # due
    checked(store, "t2", timedelta(hours=50))  # due, older
    # t3 never checked: due first
    assert [t.id for t in tracker.due(NOW)] == ["t3", "t2", "t1"]


def test_catch_up_is_spread_over_ticks(store, monkeypatch):
    tracker = make(store, n=8)
    ran = []

    def fake_check(target, *args, **kwargs):
        ran.append(target.id)
        checked(store, target.id, timedelta(0))

    monkeypatch.setattr("tracker.scheduler.check_target", fake_check)
    tracker.run_due(NOW)
    assert len(ran) == 5
    tracker.run_due(NOW)
    assert len(ran) == 8 and len(set(ran)) == 8
    tracker.run_due(NOW)
    assert len(ran) == 8  # nothing left to do
