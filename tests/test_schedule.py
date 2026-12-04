from datetime import datetime, timedelta, timezone

from tracker.config import parse_config
from tracker.schedule import interval_for, is_due, next_check_at

CONFIG = parse_config(
    {
        "tracker": {"default_interval": "24h"},
        "seasons": [
            {"name": "registration", "start": "2027-03-15", "end": "2027-04-15", "interval": "1h"},
            {"name": "crunch", "start": "2027-04-01", "end": "2027-04-02", "interval": "15m"},
        ],
        "targets": [
            {"id": "plain", "label": "P", "url": "https://x/a", "kind": "html"},
            {"id": "slow", "label": "S", "url": "https://x/b", "kind": "html", "interval": "7d", "seasons": []},
            {"id": "reg-only", "label": "R", "url": "https://x/c", "kind": "html", "seasons": ["registration"]},
        ],
    }
)


def at(text):
    return datetime.fromisoformat(text).astimezone(timezone.utc)


def test_default_and_target_interval():
    now = at("2027-01-10T12:00:00-07:00")
    assert interval_for(CONFIG.target("plain"), CONFIG, now) == timedelta(days=1)
    assert interval_for(CONFIG.target("slow"), CONFIG, now) == timedelta(days=7)


def test_season_overrides_and_shortest_wins():
    in_registration = at("2027-03-20T12:00:00-06:00")
    assert interval_for(CONFIG.target("plain"), CONFIG, in_registration) == timedelta(hours=1)
    assert interval_for(CONFIG.target("slow"), CONFIG, in_registration) == timedelta(days=7)  # opted out
    crunch = at("2027-04-01T12:00:00-06:00")
    assert interval_for(CONFIG.target("plain"), CONFIG, crunch) == timedelta(minutes=15)
    assert interval_for(CONFIG.target("reg-only"), CONFIG, crunch) == timedelta(hours=1)


def test_season_dates_are_local_time():
    # 2027-03-15 03:00 UTC is still March 14 in Edmonton: not in season yet.
    assert interval_for(CONFIG.target("plain"), CONFIG, at("2027-03-15T03:00:00+00:00")) == timedelta(days=1)
    # Last day of the season counts until local midnight.
    assert interval_for(CONFIG.target("plain"), CONFIG, at("2027-04-15T23:30:00-06:00")) == timedelta(hours=1)


def test_next_check_and_error_backoff():
    last = at("2026-12-04T10:00:00+00:00")
    hour = timedelta(hours=1)
    assert next_check_at(None, hour) is None
    assert is_due(None, last)
    assert next_check_at(last, hour) == last + hour
    assert next_check_at(last, hour, error_count=1) == last + hour
    assert next_check_at(last, hour, error_count=3) == last + 4 * hour
    assert next_check_at(last, hour, error_count=10) == last + timedelta(hours=24)  # capped
    assert next_check_at(last, timedelta(days=7), error_count=5) == last + timedelta(days=7)
