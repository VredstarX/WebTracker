"""Load and check the TOML config.

The config file lists targets (pages to watch), schedules and a few politeness
settings. Everything here is plain dataclasses so the rest of the code can just
read attributes.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


class ConfigError(Exception):
    """The config file is missing, unreadable or invalid."""


_DURATION = re.compile(r"^\s*(\d+)\s*([smhd])\s*$")
_UNITS = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def parse_duration(text: str) -> timedelta:
    """Turn "30s", "15m", "1h" or "2d" into a timedelta."""
    match = _DURATION.match(str(text))
    if not match:
        raise ConfigError(f"bad duration {text!r}: use a number and s, m, h or d, like '1h'")
    number, unit = match.groups()
    return timedelta(**{_UNITS[unit]: int(number)})


@dataclass
class Settings:
    timezone: ZoneInfo = field(default_factory=lambda: ZoneInfo("America/Edmonton"))
    default_interval: timedelta = timedelta(days=1)
    host_delay: timedelta = timedelta(seconds=5)
    timeout: timedelta = timedelta(seconds=30)
    user_agent: str = "page-tracker/0.1 (personal change monitor)"


@dataclass
class Season:
    """A date range (inclusive, local time) with its own check interval."""

    name: str
    start: date
    end: date
    interval: timedelta

    def contains(self, day: date) -> bool:
        return self.start <= day <= self.end


@dataclass
class Target:
    id: str
    label: str
    url: str
    kind: str
    # Everything else from the target's TOML table, for the kind to read.
    options: dict[str, Any] = field(default_factory=dict)
    interval: timedelta | None = None
    # Season names this target follows. None means "all seasons".
    seasons: list[str] | None = None


@dataclass
class Config:
    settings: Settings
    seasons: list[Season]
    targets: list[Target]

    def target(self, target_id: str) -> Target:
        for target in self.targets:
            if target.id == target_id:
                return target
        known = ", ".join(t.id for t in self.targets) or "none"
        raise ConfigError(f"no target with id {target_id!r} (known: {known})")


# Keys every target table may have; the rest go to Target.options.
_COMMON_KEYS = {"id", "label", "url", "kind", "interval", "seasons"}


def load_config(path: str | Path) -> Config:
    path = Path(path)
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"config file not found: {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from None
    return parse_config(raw)


def parse_config(raw: dict[str, Any]) -> Config:
    settings = _parse_settings(raw.get("tracker", {}))
    seasons = [_parse_season(s) for s in raw.get("seasons", [])]
    targets = [_parse_target(t) for t in raw.get("targets", [])]
    if "catalogue" in raw:
        targets += _expand_catalogue(raw["catalogue"])

    _check_unique([s.name for s in seasons], "season name")
    _check_unique([t.id for t in targets], "target id")
    season_names = {s.name for s in seasons}
    for target in targets:
        for name in target.seasons or []:
            if name not in season_names:
                raise ConfigError(f"target {target.id!r}: unknown season {name!r}")
        _check_kind(target)
    return Config(settings=settings, seasons=seasons, targets=targets)


def _parse_settings(raw: dict[str, Any]) -> Settings:
    s = Settings()
    if "timezone" in raw:
        try:
            s.timezone = ZoneInfo(raw["timezone"])
        except Exception:
            raise ConfigError(f"unknown timezone {raw['timezone']!r}") from None
    if "default_interval" in raw:
        s.default_interval = parse_duration(raw["default_interval"])
    if "host_delay" in raw:
        s.host_delay = parse_duration(raw["host_delay"])
    if "timeout" in raw:
        s.timeout = parse_duration(raw["timeout"])
    if "user_agent" in raw:
        s.user_agent = str(raw["user_agent"])
    return s


def _parse_season(raw: dict[str, Any]) -> Season:
    try:
        season = Season(
            name=str(raw["name"]),
            start=_as_date(raw["start"]),
            end=_as_date(raw["end"]),
            interval=parse_duration(raw["interval"]),
        )
    except KeyError as exc:
        raise ConfigError(f"season is missing {exc.args[0]!r}") from None
    if season.end < season.start:
        raise ConfigError(f"season {season.name!r} ends before it starts")
    return season


def _as_date(value: Any) -> date:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise ConfigError(f"bad date {value!r}: use YYYY-MM-DD") from None


def _parse_target(raw: dict[str, Any]) -> Target:
    for key in ("id", "label", "url", "kind"):
        if key not in raw:
            raise ConfigError(f"target {raw.get('id', '?')!r} is missing {key!r}")
    if not _ID.match(raw["id"]):
        raise ConfigError(f"target id {raw['id']!r}: use lowercase letters, digits, - and _")
    return Target(
        id=raw["id"],
        label=str(raw["label"]),
        url=str(raw["url"]),
        kind=str(raw["kind"]),
        options={k: v for k, v in raw.items() if k not in _COMMON_KEYS},
        interval=parse_duration(raw["interval"]) if "interval" in raw else None,
        seasons=list(raw["seasons"]) if "seasons" in raw else None,
    )


def _expand_catalogue(raw: dict[str, Any]) -> list[Target]:
    """Turn the [catalogue] block into one class_schedule target per course."""
    template = raw.get("url_template", "https://apps.ualberta.ca/catalogue/course/{subject}/{number}")
    subject = str(raw.get("subject", "")).lower()
    if not subject:
        raise ConfigError("[catalogue] needs a subject, like subject = \"cmput\"")
    shared = {k: v for k, v in raw.items() if k not in {"url_template", "subject", "courses"}}
    targets = []
    for number in raw.get("courses", []):
        table = dict(shared)
        table.update(
            id=f"{subject}-{number}",
            label=f"{subject.upper()} {number}",
            url=template.format(subject=subject, number=number),
            kind="class_schedule",
        )
        targets.append(_parse_target(table))
    return targets


def _check_unique(values: list[str], what: str) -> None:
    seen = set()
    for value in values:
        if value in seen:
            raise ConfigError(f"duplicate {what} {value!r}")
        seen.add(value)


def _check_kind(target: Target) -> None:
    # Imported here to avoid a circular import (kinds import config).
    from tracker.kinds import KINDS

    module = KINDS.get(target.kind)
    if module is None:
        raise ConfigError(
            f"target {target.id!r}: unknown kind {target.kind!r} (known: {', '.join(sorted(KINDS))})"
        )
    validate = getattr(module, "validate", None)
    if validate is not None:
        try:
            validate(target)
        except ConfigError as exc:
            raise ConfigError(f"target {target.id!r}: {exc}") from None
