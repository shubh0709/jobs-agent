"""Phone calls the owner logs, and working out who a number belongs to. No model, no network.

A number is matched on its last ten digits, so "+91 98765 43210", "098765-43210" and
"9876543210" are the same phone. Sources are recruiter contacts (phones found in email
signatures) and calls logged earlier.
"""

import re
from typing import Any


def normalize(number: str) -> str:
    """The last ten digits of a phone number, or "" if it has fewer than ten."""
    digits = re.sub(r"\D", "", number or "")
    return digits[-10:] if len(digits) >= 10 else ""


def who_is(
    number: str,
    contacts: dict[str, dict[str, Any]],
    calls: dict[str, dict[str, Any]],
) -> list[dict[str, str]]:
    """Everyone known for this number: {name, company, source}, contacts first, each once."""
    wanted = normalize(number)
    if not wanted:
        return []
    found: list[dict[str, str]] = []

    def add(name: str, company: str, source: str) -> None:
        entry = {"name": name.strip(), "company": company.strip(), "source": source}
        key = (entry["name"].lower(), entry["company"].lower())
        if (entry["name"] or entry["company"]) and key not in {
            (f["name"].lower(), f["company"].lower()) for f in found
        }:
            found.append(entry)

    for address, contact in contacts.items():
        if wanted in [normalize(phone) for phone in contact.get("phones", [])]:
            add(
                contact.get("name", ""),
                "; ".join(contact.get("companies", [])),
                f"email from {address}",
            )
    for call in sorted(calls.values(), key=lambda c: c.get("at", ""), reverse=True):
        if normalize(call.get("number", "")) == wanted:
            add(
                call.get("name", ""),
                call.get("company", ""),
                f"call logged {call.get('at', '')[:10]}",
            )
    return found


def new_call(
    number: str, name: str, company: str, note: str, at: str
) -> tuple[str, dict[str, str]]:
    """The id and record for a logged call. Raises ValueError for an unusable number."""
    digits = normalize(number)
    if not digits:
        raise ValueError("A phone number needs at least ten digits")
    record = {
        "number": digits,
        "name": name.strip()[:80],
        "company": company.strip()[:80],
        "note": note.strip()[:500],
        "at": at,
    }
    return f"{at}:{digits}", record
