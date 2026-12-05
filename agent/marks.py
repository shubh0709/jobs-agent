"""Marks the owner puts on an application from the dashboard. No model involved.

Two kinds: "closed" (finished with it, for a stated reason) and "interviewed" (the interview has
taken place, now waiting to hear). A mark records the time of the application's latest mail when
it was made, and holds only until a newer mail arrives: a company that writes again re-opens
itself. This module is shared by the daily job and the dashboard, so it imports nothing heavy.
"""

from datetime import date
from typing import Any

CLOSED_KIND, INTERVIEWED_KIND = "closed", "interviewed"
REASONS = ("no response", "rejected", "not interested", "other")
FOLLOW_UP_AFTER_DAYS = 3
AUTO_CLOSE_AFTER_DAYS = 21  # the same number as the tracker's "stale" rule
_ABOUT_AN_APPLICATION = ("reply", "followup", "prepare")


def in_force(mark: dict[str, Any] | None, last_mail_at: str) -> bool:
    """True while no mail has arrived since the mark was made."""
    return bool(mark) and last_mail_at <= mark.get("last_mail_at", "")


def application_of(action_key: str) -> str:
    """The application an action is about ('reply:acme:2026-11-10' -> 'acme'), or ""."""
    parts = action_key.split(":")
    if parts[0] in _ABOUT_AN_APPLICATION and len(parts) >= 3:
        return ":".join(parts[1:-1])
    return ""


def follow_up_due(interviewed_on: str, today: date) -> bool:
    """A few quiet days after an interview, until the application closes by itself."""
    quiet = (today - date.fromisoformat(interviewed_on[:10])).days
    return FOLLOW_UP_AFTER_DAYS <= quiet <= AUTO_CLOSE_AFTER_DAYS
