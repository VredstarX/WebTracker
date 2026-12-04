"""Spotting login pages.

Logging in with a real browser is not built yet (see the README). For now the
tracker only needs to notice when a page sends it to a login screen.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from tracker.config import Target
from tracker.http import FetchError
from tracker.kinds.base import LoginNeeded

# Paths that look like a sign-in step (UofA uses SAML; others use /login, /signin, ...).
_LOGIN_PATH = re.compile(r"(^|/)(login|log-in|signin|sign-in|saml2?|sso|idp|cas|auth|oauth2?)(/|$|\?)", re.I)


def looks_like_login_url(url: str) -> bool:
    parts = urlsplit(url)
    return bool(_LOGIN_PATH.search(parts.path)) or parts.netloc.startswith(("login.", "sso.", "idp.", "auth."))


def check_not_login_page(target: Target, final_url: str, *, login_needed: bool = False) -> None:
    """Fail if a fetch ended on a login page.

    For most kinds that is an error on the target. Kinds whose whole point is
    logged-in data (class_schedule) pass login_needed=True to raise LoginNeeded
    instead, which becomes a `login_needed` change.
    """
    if not looks_like_login_url(final_url):
        return
    message = f"{target.url} redirected to a login page ({final_url})"
    if login_needed:
        raise LoginNeeded(message)
    raise FetchError(message)
