"""Turn application and contact records into the rows of the Pipeline and Recruiters tabs.

The sheet is a view: records live in the store and these tabs are rewritten from them. The one
thing the owner types here, the "My notes" column, is read back before each rewrite and kept,
matched by the row's key in the last column.
"""

from typing import Any

from agent.sheets_client import SheetsClient

PIPELINE_TAB, RECRUITERS_TAB, ROLES_TAB = "Pipeline", "Recruiters", "Roles"
NOTES, KEY = "My notes", "Key"
PIPELINE_HEADER = [
    "Action",
    "Company",
    "Stage",
    "Waiting on",
    "Quiet days",
    "Next date",
    "Roles",
    "Via",
    "Last mail",
    "Next step",
    "Contacts",
    "Open in Gmail",
    NOTES,
    KEY,
]
RECRUITERS_HEADER = [
    "Name",
    "Email",
    "Phones",
    "Companies",
    "Last contact",
    "Last subject",
    NOTES,
    KEY,
]
ROLES_HEADER = [
    "Posted",
    "Tier",
    "Company",
    "Title",
    "Location",
    "Connection",
    "Link",
    "First seen",
    NOTES,
    KEY,
]
STAGE_LABELS = {
    "outreach": "Recruiter reached out",
    "application_received": "Applied",
    "assessment": "Test / AI interview",
    "interview": "Interview",
    "offer": "Offer",
    "rejection": "Rejected",
    "other": "Other",
}
THREAD_LINK = "https://mail.google.com/mail/u/0/#all/"


def action_of(application: dict[str, Any]) -> str:
    if application["reply_needed"]:
        return "Reply"
    if application["follow_up_due"]:
        return "Follow up"
    if application.get("stale"):
        return "Stale"
    return ""


def _day(iso: str) -> str:
    return iso[:10]


def _label(stage: str) -> str:
    return STAGE_LABELS.get(stage, stage)


def roles_text(application: dict[str, Any]) -> str:
    """The roles, each with its own stage when the company has several."""
    stages = application.get("role_stages") or {}
    if not stages:
        return "; ".join(application["roles"])
    return "; ".join(f"{role} [{_label(stage)}]" for role, stage in stages.items())


def _sort_key(application: dict[str, Any]):
    order = {"Reply": 0, "Follow up": 1, "": 2, "Stale": 3}[action_of(application)]
    if application["stage"] == "rejection":
        order = 4
    return (order, _negated(application["last_inbound_at"]))


def _negated(text: str) -> list[int]:
    """Sort key that orders ISO timestamps newest first."""
    return [-ord(char) for char in text]


def notes_by_key(
    rows: list[list[str]], header: list[str], column: str = NOTES
) -> dict[str, str]:
    """What the owner typed in "My notes", by row key, from a tab's current rows."""
    if not rows or [cell.strip() for cell in rows[0]] != header:
        return {}
    notes_at, key_at = header.index(column), header.index(KEY)
    notes = {}
    for row in rows[1:]:
        if len(row) > key_at and row[key_at] and row[notes_at].strip():
            notes[row[key_at]] = row[notes_at]
    return notes


def pipeline_rows(
    applications: dict[str, dict[str, Any]], notes: dict[str, str]
) -> list[list]:
    ordered = sorted(applications.items(), key=lambda item: _sort_key(item[1]))
    return [
        [
            action_of(app),
            app["company"],
            _label(app["stage"]),
            app["waiting_on"],
            app["quiet_days"],
            app["next_event_date"],
            roles_text(app),
            "; ".join(app["via_agency"]),
            _day(app["last_inbound_at"]),
            app["next_step"],
            "; ".join(app["contacts"]),
            THREAD_LINK + app["events"][-1]["thread_id"],
            notes.get(key, ""),
            key,
        ]
        for key, app in ordered
    ]


def recruiter_rows(
    contacts: dict[str, dict[str, Any]], notes: dict[str, str]
) -> list[list]:
    ordered = sorted(
        contacts.items(), key=lambda item: _negated(item[1].get("last_contact_at", ""))
    )
    return [
        [
            contact["name"],
            contact["email"],
            ", ".join(contact["phones"]),
            "; ".join(contact["companies"]),
            _day(contact.get("last_contact_at", "")),
            contact.get("last_subject", ""),
            notes.get(address, ""),
            address,
        ]
        for address, contact in ordered
    ]


def sync_tabs(
    client: SheetsClient,
    applications: dict[str, dict[str, Any]],
    contacts: dict[str, dict[str, Any]],
) -> dict[str, int]:
    """Rewrite both tabs from the records, keeping the owner's notes. Returns row counts."""
    pipeline_notes = notes_by_key(client.read_tab(PIPELINE_TAB), PIPELINE_HEADER)
    recruiter_notes = notes_by_key(client.read_tab(RECRUITERS_TAB), RECRUITERS_HEADER)
    pipeline = pipeline_rows(applications, pipeline_notes)
    recruiters = recruiter_rows(contacts, recruiter_notes)
    client.replace_tab(PIPELINE_TAB, PIPELINE_HEADER, pipeline)
    client.replace_tab(RECRUITERS_TAB, RECRUITERS_HEADER, recruiters)
    return {PIPELINE_TAB: len(pipeline), RECRUITERS_TAB: len(recruiters)}


_PREFERRED_CITY = ("pune", "bengaluru", "bangalore", "remote")


def _role_sort_key(role: dict[str, Any]):
    """A connection first, then tier, then the owner's preferred cities, then newest."""
    place = role.get("location", "").lower()
    return (
        0 if role.get("connection") else 1,
        role.get("tier", "Z"),
        0 if any(city in place for city in _PREFERRED_CITY) else 1,
        _negated(role.get("posted") or role.get("first_seen", "")),
        role.get("company", ""),
    )


def roles_rows(roles: dict[str, dict[str, Any]], notes: dict[str, str]) -> list[list]:
    ordered = sorted(roles.items(), key=lambda item: _role_sort_key(item[1]))
    return [
        [
            role.get("posted", ""),
            role.get("tier", ""),
            role["company"],
            role["title"],
            role.get("location", ""),
            role.get("connection", ""),
            role.get("url", ""),
            role.get("first_seen", ""),
            notes.get(role_id, ""),
            role_id,
        ]
        for role_id, role in ordered
    ]


def sync_roles(client: SheetsClient, roles: dict[str, dict[str, Any]]) -> int:
    """Rewrite the Roles tab from role records, keeping the owner's notes. Returns the row count."""
    notes = notes_by_key(client.read_tab(ROLES_TAB), ROLES_HEADER)
    rows = roles_rows(roles, notes)
    client.replace_tab(ROLES_TAB, ROLES_HEADER, rows)
    return len(rows)


TODAY_TAB, DONE = "Today", "Done"
QUEUE_TAB = "Queue"
CALLS_TAB = "Calls"
CALLS_HEADER = ["Date", "Number", "Name", "Company", "Note", "Known as", KEY]
QUEUE_HEADER = [
    "Received",
    "Source",
    "Company",
    "Title",
    "Location",
    "Experience",
    "Salary",
    "Link",
    DONE,
    KEY,
]
TODAY_HEADER = [
    "#",
    "Action",
    "Company",
    "What",
    "Why",
    "Contact",
    "Link",
    "Draft",
    "Find people",
    DONE,
    KEY,
]
# Header rows this tab had before; a tab with one of these is still ours to rewrite.
TODAY_EARLIER_HEADERS = (
    ["#", "Action", "Company", "What", "Why", "Contact", "Link", DONE, KEY],
)


def today_rows(actions: list[dict[str, Any]]) -> list[list]:
    return [
        [
            a["priority"],
            a["type"],
            a["company"],
            a["what"],
            a["why"],
            a["contact"],
            a["link"],
            a.get("draft", ""),
            a.get("find_people", ""),
            "",
            a["key"],
        ]
        for a in actions
    ]


def done_keys(client: SheetsClient) -> set[str]:
    """Keys of the Today rows where the owner typed anything in the Done column."""
    rows = client.read_tab(TODAY_TAB)
    for header in (TODAY_HEADER, *TODAY_EARLIER_HEADERS):
        marked = notes_by_key(rows, header, DONE)
        if marked:
            return set(marked)
    return set()


def sync_today(client: SheetsClient, actions: list[dict[str, Any]]) -> int:
    """Rewrite the Today tab with the open actions. Returns the row count."""
    rows = today_rows(actions)
    client.replace_tab(TODAY_TAB, TODAY_HEADER, rows, TODAY_EARLIER_HEADERS)
    return len(rows)


def queue_rows(leads: list[dict[str, Any]]) -> list[list]:
    return [
        [
            lead["received"],
            lead["source"],
            lead["company"],
            lead["title"],
            lead["location"],
            lead["experience"],
            lead["salary"],
            lead["link"],
            "",
            f"lead:{lead['id']}",
        ]
        for lead in leads
    ]


def queue_done_keys(client: SheetsClient) -> set[str]:
    """Keys of the Queue rows where the owner typed anything in the Done column."""
    return set(notes_by_key(client.read_tab(QUEUE_TAB), QUEUE_HEADER, DONE))


def sync_queue(client: SheetsClient, leads: list[dict[str, Any]]) -> int:
    rows = queue_rows(leads)
    client.replace_tab(QUEUE_TAB, QUEUE_HEADER, rows)
    return len(rows)


def sync_calls(client: SheetsClient, calls: list[dict[str, Any]]) -> int:
    """Rewrite the Calls tab, newest first. Each call carries `known`: who the number is."""
    rows = [
        [
            call["at"][:10],
            call["number"],
            call["name"],
            call["company"],
            call["note"],
            " | ".join(
                ", ".join(part for part in (k["name"], k["company"]) if part)
                for k in call["known"]
            ),
            call["id"],
        ]
        for call in calls
    ]
    client.replace_tab(CALLS_TAB, CALLS_HEADER, rows)
    return len(rows)
