"""Decide how often each target is checked and whether it is due now."""

from __future__ import annotations

from datetime import datetime, timedelta

from tracker.config import Config, Target

# After repeated errors a target waits longer, but never more than this
# (or its own interval, if that is longer).
MAX_ERROR_BACKOFF = timedelta(hours=24)


def interval_for(target: Target, config: Config, now: datetime) -> timedelta:
    """The check interval that applies to `target` at `now`.

    1. If today (local time) is inside one of the target's seasons, the
       shortest such season interval wins.
    2. Otherwise the target's own `interval`, else the default.
    """
    today = now.astimezone(config.settings.timezone).date()
    names = target.seasons  # None = every season
    active = [
        s.interval
        for s in config.seasons
        if (names is None or s.name in names) and s.contains(today)
    ]
    if active:
        return min(active)
    return target.interval or config.settings.default_interval


def next_check_at(
    last_checked: datetime | None, interval: timedelta, error_count: int = 0
) -> datetime | None:
    """When the target should next run. None means "never checked: run now"."""
    if last_checked is None:
        return None
    wait = interval
    if error_count > 1:
        # Double the wait for each error after the first, up to a cap.
        cap = max(interval, MAX_ERROR_BACKOFF)
        wait = min(interval * 2 ** (error_count - 1), cap)
    return last_checked + wait


def is_due(next_at: datetime | None, now: datetime) -> bool:
    return next_at is None or next_at <= now
