"""What every source kind shares.

A kind is a module with:

    def fetch(target: Target, ctx: FetchContext) -> Snapshot
        Read the target and return a normalized snapshot.
        Raise NotModified (from tracker.http) when nothing changed,
        LoginNeeded when the page hides what we need behind a login,
        or any other exception for an error.

    def compare(old: Snapshot, new: Snapshot, target: Target) -> list[Change]   (optional)
        Turn two different snapshots into changes. Kinds without it get the
        shared text diff from tracker.detect.

    def validate(target: Target) -> None   (optional)
        Check the kind-specific options at config load; raise ConfigError.

    def doctor(target: Target, ctx: FetchContext) -> str   (optional)
        A quick health check for `tracker doctor`; return a one-line status.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from typing import Any, Mapping

from tracker.config import Settings
from tracker.http import PoliteClient


class LoginNeeded(Exception):
    """The page wants a login before it shows what this target needs."""


@dataclass
class Snapshot:
    # Normalized text: what a human-readable diff is made from.
    text: str
    # Structured fields for kinds that compare fields, not text.
    data: dict[str, Any] | None = None
    # Validators for the next conditional request.
    etag: str | None = None
    last_modified: str | None = None

    @property
    def content_hash(self) -> str:
        """Hash of what counts as "the content". ETags don't count."""
        payload = self.text
        if self.data is not None:
            payload += "\n" + json.dumps(self.data, sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass
class Change:
    type: str
    summary: str
    diff: str | None = None
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None


@dataclass
class FetchContext:
    http: PoliteClient
    settings: Settings
    # The last stored snapshot, or None on the first check.
    previous: Snapshot | None = None
    env: Mapping[str, str] = field(default_factory=lambda: os.environ)
