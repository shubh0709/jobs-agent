"""A log of the people the owner asked for a referral. No model involved.

Each ask is one person at one company. Its status moves by hand on the dashboard; a few quiet
days after the last change, a nudge is suggested once. Nothing here contacts anyone: the owner
sends every message. Shared with the dashboard, so this module imports nothing heavy.
"""

import re
from datetime import date
from typing import Any

ASK_KIND = "ask"
STATUSES = ("asked", "accepted", "referred", "no reply", "declined")
WAITING = ("asked", "accepted")  # statuses in which a nudge makes sense
NUDGE_AFTER_DAYS, NUDGE_UNTIL_DAYS = 3, 21
FOLLOW_UP = "Referral follow-up"
DEFAULT_NUDGE = (
    "Hi {first_name}, just checking in on my note about the {role} role at {company}. "
    "No worries if it isn't possible, and thanks either way!"
)


def same_person(person: str, company: str) -> str:
    """What makes two asks the same person at the same company."""
    return re.sub(r"[^a-z0-9]", "", (person + "@" + company).lower())


def new_ask(
    person: str, company: str, role: str, profile_url: str, now_ms: int, today: str
) -> tuple[str, dict[str, str]]:
    """The id and record for a logged ask. Raises ValueError without a person and a company."""
    person, company = person.strip()[:80], company.strip()[:80]
    if not person or not company:
        raise ValueError("An ask needs the person's name and the company")
    url = profile_url.strip()[:300]
    record = {
        "person": person,
        "company": company,
        "role": role.strip()[:160],
        "profile_url": url if url.startswith("https://") else "",
        "status": "asked",
        "on": today,
        "touched": today,
        "note": "",
    }
    return f"{today}:{now_ms}", record


def nudges(
    asks: dict[str, dict[str, Any]], done: set[str], today: date, template: str = ""
) -> list[dict[str, Any]]:
    """A Today action for each ask that has been waiting a few days, oldest first."""
    actions = []
    for ask_id, ask in sorted(
        asks.items(), key=lambda item: item[1].get("touched", "")
    ):
        quiet = (today - date.fromisoformat(ask["touched"])).days
        key = f"ask:{ask_id}:{ask['touched']}"
        waiting = ask.get("status") in WAITING
        if (
            not waiting
            or key in done
            or not NUDGE_AFTER_DAYS <= quiet <= NUDGE_UNTIL_DAYS
        ):
            continue
        words = {
            "first_name": ask["person"].split()[0],
            "company": ask["company"],
            "role": ask.get("role") or "open",
        }
        draft = template or DEFAULT_NUDGE
        for name, value in words.items():
            draft = draft.replace("{" + name + "}", value)
        actions.append(
            {
                "key": key,
                "type": FOLLOW_UP,
                "company": ask["company"],
                "what": " · ".join(
                    part for part in (ask["person"], ask.get("role", "")) if part
                ),
                "why": f"{ask['status'].capitalize()} {quiet} days ago, nothing since",
                "contact": ask["person"],
                "link": ask.get("profile_url", ""),
                "draft": draft,
                "find_people": "",
            }
        )
    return actions
