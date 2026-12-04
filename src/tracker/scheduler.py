"""Run due targets in the background.

Every minute a single job looks for targets whose next check time has passed
and runs a few of them, one after another, most overdue first. On startup this
same job catches up on anything missed while the tracker was down, spread
over the first few minutes rather than all at once.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone

from apscheduler.schedulers.background import BackgroundScheduler

from tracker.config import Config, Target
from tracker.db import Store, parse_iso
from tracker.http import PoliteClient
from tracker.runner import CheckResult, check_target
from tracker.schedule import interval_for, is_due, next_check_at

log = logging.getLogger("tracker")

TICK_SECONDS = 60
MAX_PER_TICK = 5


class Tracker:
    def __init__(self, config: Config, store: Store, http: PoliteClient) -> None:
        self.config = config
        self.store = store
        self.http = http
        self.last_tick_at: datetime | None = None
        self._running = threading.Lock()

    def next_check(self, target: Target, now: datetime) -> datetime | None:
        state = self.store.state(target.id)
        return next_check_at(
            parse_iso(state.last_checked_at),
            interval_for(target, self.config, now),
            state.error_count,
        )

    def due(self, now: datetime) -> list[Target]:
        """Due targets, most overdue first (never-checked ones first of all)."""
        pending = []
        for target in self.config.targets:
            next_at = self.next_check(target, now)
            if is_due(next_at, now):
                pending.append((next_at or datetime.min.replace(tzinfo=timezone.utc), target))
        pending.sort(key=lambda item: item[0])
        return [target for _, target in pending]

    def run_due(self, now: datetime | None = None, limit: int = MAX_PER_TICK) -> list[CheckResult]:
        if not self._running.acquire(blocking=False):
            return []  # previous tick still running
        try:
            now = now or datetime.now(timezone.utc)
            self.last_tick_at = now
            results = []
            for target in self.due(now)[:limit]:
                results.append(check_target(target, self.store, self.http, self.config.settings))
            return results
        finally:
            self._running.release()


def start_scheduler(tracker: Tracker) -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone=tracker.config.settings.timezone)
    scheduler.add_job(
        tracker.run_due,
        "interval",
        seconds=TICK_SECONDS,
        next_run_time=datetime.now(timezone.utc),  # first tick right away
        max_instances=1,
        coalesce=True,
        id="tick",
    )
    scheduler.start()
    log.info("scheduler started: %d targets", len(tracker.config.targets))
    return scheduler
