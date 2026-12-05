"""Turn per-email hiring facts into one record per company, and a contact list.

Pure functions: no Gmail, no model, no database. An application is keyed by company. Several
roles at one company share the record; each role keeps its own stage, so one rejected role does
not close a company where other roles are still open. Records are plain dicts so they go
straight into the store and the sheet.
"""

import re
from datetime import datetime
from typing import Any

from agent.extract import MailFacts, find_phones
from agent.schemas import Email
from agent.triage import HIRING_SYSTEM_DOMAINS

FOLLOW_UP_AFTER_DAYS = 3
STALE_AFTER_DAYS = 21  # quiet this long, an application counts as closed
# How far along each kind of event is. A later, further-along event moves the stage forward.
_RANK = {
    "other": 0,
    "outreach": 1,
    "application_received": 2,
    "assessment": 3,
    "interview": 4,
    "offer": 5,
}
CLOSED_STAGES = ("rejection", "offer")
_COMPANY_NOISE = re.compile(
    r"\b(pvt|private|ltd|limited|inc|llp|llc|corp|corporation|co|india|group|and|the|"
    r"technologies|technology|solutions|services|software|systems)\b"
)
# Different names for one company, by key. Add to this as the sheet shows new splits.
ALIASES = {
    "ltm": "ltimindtree",
    "ltmindtree": "ltimindtree",
    "lti": "ltimindtree",
    "jpmorgan": "jpmorganchase",
    "jpmc": "jpmorganchase",
    "bnymellon": "bny",
    "purestorage": "everpure",
}
_AUTOMATED = re.compile(
    r"(^|[._-])(notifications?|alerts?|mailer|sender|admin|info|support|careerhub|jobs?|"
    r"interview\d*|proctor\d*|hr|talent|recruitment|hiring|team)([._-]|$)"
)
# Anywhere in the part before the @, these mean a shared or automated mailbox.
_AUTOMATED_ANYWHERE = (
    "noreply",
    "no-reply",
    "no_reply",
    "donotreply",
    "do-not-reply",
    "autoreply",
    "careers",
    "career",
    "recruiting",
)
_REFERRAL = re.compile(r"referr", re.IGNORECASE)


def company_key(name: str) -> str:
    """A stable key for a company name: 'Acme Technologies Pvt. Ltd.' and 'ACME' are the same,
    as are 'Taylor & Francis' / 'Taylor and Francis' and 'JPMorganChase' / 'JPMorgan Chase'."""
    text = re.sub(r"\(.*?\)", " ", name.lower())  # "Everpure (formerly Pure Storage)"
    text = text.rpartition(" for ")[2]  # "Quess IT for Mastercard" is a Mastercard job
    text = re.sub(r"[^a-z0-9 ]", " ", text)
    core = _COMPANY_NOISE.sub(" ", text).split()
    key = "".join(core or text.split())
    return ALIASES.get(key, key)


def is_person_address(address: str) -> bool:
    """False for automated or shared senders: noreply@, careers1@, acme@acme.com, and anything
    sent by a hiring system such as Workday."""
    local, _, domain = address.lower().partition("@")
    if not local or local == domain.split(".")[0]:
        return False
    if any(domain == d or domain.endswith("." + d) for d in HIRING_SYSTEM_DOMAINS):
        return False
    if any(token in local for token in _AUTOMATED_ANYWHERE):
        return False
    return not _AUTOMATED.search(local)


def is_person(email: Email) -> bool:
    return is_person_address(email.sender_address)


def _iso(moment: datetime | None) -> str:
    return moment.isoformat() if moment else ""


def event_from(email: Email, facts: MailFacts) -> dict[str, Any]:
    return {
        "email_id": email.id,
        "thread_id": email.thread_id,
        "at": _iso(email.received_at),
        "kind": facts.kind,
        "role": facts.role,
        "job_ref": job_ref(email.subject),
        "via_agency": facts.via_agency,
        "from": email.sender_address,
        "from_person": is_person(email),
        "contact_name": facts.contact_name,
        "subject": email.subject[:120],
        "event_date": facts.event_date,
        "needs_my_reply": facts.needs_my_reply,
        "next_step": facts.next_step,
    }


def _stage(events: list[dict[str, Any]]) -> str:
    stage = "other"
    for event in events:  # oldest first
        kind = event["kind"]
        if kind == "rejection":
            stage = "rejection"
        elif kind == "other":
            continue  # logistics never move the stage
        elif stage == "rejection" or _RANK[kind] >= _RANK[stage]:
            # A real step after a rejection (a re-opened process) re-opens it.
            stage = kind
    return stage


def _role_id(event: dict[str, Any]) -> str:
    """What identifies the role an event is about: the job number when the subject carries one
    (it never varies), else the role title. Empty when the mail names neither."""
    ref = event.get("job_ref", "")
    return f"#{ref}" if ref else event["role"].strip().lower()


def _stages(events: list[dict[str, Any]]) -> tuple[str, dict[str, str]]:
    """The company's stage, and each role's own stage when there are several roles.

    Mail that identifies no role counts for every role. The company is as far along as its
    furthest role that is still open; it is rejected only when every role is.
    """
    names: dict[str, str] = {}
    for event in events:
        role_id = _role_id(event)
        if not role_id:
            continue
        title = event["role"].strip()
        ref = event.get("job_ref", "")
        label = f"{title} (job {ref})" if title and ref else title or f"Job {ref}"
        if role_id not in names or (title and names[role_id].startswith("Job ")):
            names[role_id] = label
    if len(names) <= 1:
        return _stage(events), {}
    by_role = {
        name: _stage([e for e in events if _role_id(e) in ("", role_id)])
        for role_id, name in names.items()
    }
    still_open = [stage for stage in by_role.values() if stage != "rejection"]
    if not still_open:
        return "rejection", by_role
    return max(still_open, key=lambda stage: _RANK[stage]), by_role


def _distinct(values) -> list[str]:
    seen: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.append(value)
    return seen


def _latest_past_event(events: list[dict[str, Any]], now: datetime) -> datetime | None:
    """The most recent interview/test date that is before today, as a datetime."""
    latest = None
    for event in events:
        try:
            when = datetime.fromisoformat(event["event_date"][:10])
        except ValueError:
            continue  # empty, or not a date
        when = when.replace(tzinfo=now.tzinfo)
        if when.date() < now.date() and (latest is None or when > latest):
            latest = when
    return latest


def build_application(
    company: str,
    events: list[dict[str, Any]],
    sent_at_by_thread: dict[str, str],
    now: datetime,
) -> dict[str, Any]:
    """One application record from all its events.

    `sent_at_by_thread` maps a Gmail thread id to the time of the owner's latest reply in it.
    """
    by_id = {event["email_id"]: event for event in events}
    events = sorted(by_id.values(), key=lambda e: e["at"])
    last = events[-1]
    last_inbound = last["at"]
    last_outbound = max(
        (sent_at_by_thread.get(e["thread_id"], "") for e in events), default=""
    )
    stage, role_stages = _stages(events)
    replied_since = bool(last_outbound) and last_outbound > last_inbound
    # An interview or test whose date has passed since their last mail has happened: the ball
    # is in their court, and the quiet period counts from that day.
    happened = _latest_past_event(events, now)
    happened_since = happened is not None and happened.isoformat() > last_inbound
    from_person = last.get("from_person", True)
    # An automated mail only needs action when it is an invitation to an interview or test.
    asks_me = last["needs_my_reply"] and (
        from_person or last["kind"] in ("interview", "assessment")
    )
    # A recruiter who wrote about a role and has had no answer is waiting on the owner.
    unanswered_outreach = stage == "outreach" and from_person
    if replied_since or happened_since:
        waiting_on = "them"
    else:
        waiting_on = "me" if asks_me or unanswered_outreach else "them"
    last_activity = max(
        last_inbound, last_outbound, happened.isoformat() if happened_since else ""
    )
    quiet_days = (
        (now - datetime.fromisoformat(last_activity)).days if last_activity else 0
    )
    rejected = stage == "rejection"
    stale = stage not in CLOSED_STAGES and quiet_days > STALE_AFTER_DAYS
    today = now.date().isoformat()
    return {
        "company": company,
        "roles": _distinct(e["role"] for e in events),
        "role_stages": role_stages,
        "via_agency": _distinct(e["via_agency"] for e in events),
        "stage": stage,
        "waiting_on": "nobody" if rejected else waiting_on,
        "reply_needed": waiting_on == "me" and not rejected and not stale,
        "follow_up_due": (
            stage not in CLOSED_STAGES
            and waiting_on == "them"
            and FOLLOW_UP_AFTER_DAYS <= quiet_days <= STALE_AFTER_DAYS
        ),
        "stale": stale,
        "quiet_days": quiet_days,
        "last_inbound_at": last_inbound,
        "last_outbound_at": last_outbound,
        "next_step": last["next_step"],
        "next_event_date": min(
            (e["event_date"] for e in events if e["event_date"][:10] >= today),
            default="",
        ),
        "last_event_date": happened.date().isoformat() if happened else "",
        "contacts": _distinct(e["from"] for e in events),
        "events": events,
    }


_JOB_REF = (
    re.compile(
        r"\bjob\s*(?:number|no\.?|id|ref(?:erence)?)\s*[:#]?\s*(\d{5,})", re.IGNORECASE
    ),
    re.compile(r"\b(?:JR|REQ|R)[-_ ]?(\d{5,})\b"),
    re.compile(r"[-\u2013]\s?(\d{5,})\b(?!\s*(?:am|pm|:))", re.IGNORECASE),
)


def job_ref(subject: str) -> str:
    """The job or requisition number in a subject line, if it has one."""
    for pattern in _JOB_REF:
        match = pattern.search(subject)
        if match:
            return match.group(1)
    return ""


def belongs(email: Email, facts: MailFacts) -> bool:
    """Whether this mail belongs in the tracker at all."""
    if not facts.is_hiring_related:
        return False
    # "Outreach" from an automated sender is a job alert or marketing, not a recruiter. The one
    # exception is a referral notice, which a hiring system sends on a colleague's behalf.
    automated_outreach = facts.kind == "outreach" and not is_person(email)
    return not automated_outreach or bool(_REFERRAL.search(email.subject))


def merge_applications(
    existing: dict[str, dict[str, Any]],
    pairs: list[tuple[Email, MailFacts]],
    sent: list[Email],
    now: datetime,
) -> dict[str, dict[str, Any]]:
    """Existing application records plus newly extracted mail, keyed by company key.

    Mail in a Gmail thread that already belongs to an application joins that application,
    whatever company name the model read from it (an agency's follow-up often names only the
    agency). Every record is rebuilt so quiet days and flags are current as of `now`. A record
    with nothing but logistics mail is left out.
    """
    events: dict[str, list[dict[str, Any]]] = {
        key: list(app.get("events", [])) for key, app in existing.items()
    }
    names = {key: app["company"] for key, app in existing.items()}
    key_of_thread = {
        event["thread_id"]: key
        for key, app in existing.items()
        for event in app["events"]
    }
    key_of_job = {
        event["job_ref"]: key
        for key, app in existing.items()
        for event in app["events"]
        if event.get("job_ref")
    }
    for email, facts in sorted(pairs, key=lambda pair: _iso(pair[0].received_at)):
        if not belongs(email, facts):
            continue
        ref = job_ref(email.subject)
        # In order of trust: the thread it continues, the company the model read, and the job
        # number another mail of a known application carried.
        key = (
            key_of_thread.get(email.thread_id)
            or company_key(facts.company)
            or key_of_job.get(ref, "")
        )
        if not key:
            continue
        if ref:
            key_of_job.setdefault(ref, key)
        key_of_thread.setdefault(email.thread_id, key)
        names.setdefault(key, facts.company.strip())
        events.setdefault(key, []).append(event_from(email, facts))

    sent_at: dict[str, str] = {}
    for app in existing.values():
        for event in app.get("events", []):
            sent_at.setdefault(event["thread_id"], app.get("last_outbound_at", ""))
    for email in sent:
        at = _iso(email.received_at)
        if at > sent_at.get(email.thread_id, ""):
            sent_at[email.thread_id] = at

    built = {
        key: build_application(names[key], key_events, sent_at, now)
        for key, key_events in events.items()
        if key_events
    }
    return {key: app for key, app in built.items() if app["stage"] != "other"}


def merge_contacts(
    existing: dict[str, dict[str, Any]], pairs: list[tuple[Email, MailFacts]]
) -> dict[str, dict[str, Any]]:
    """Contact records keyed by email address, for mail written by a person."""
    contacts = {address: dict(contact) for address, contact in existing.items()}
    ordered = sorted(pairs, key=lambda pair: _iso(pair[0].received_at))
    for email, facts in ordered:
        if not facts.is_hiring_related or not is_person(email):
            continue
        address = email.sender_address
        contact = contacts.setdefault(
            address,
            {"email": address, "name": "", "phones": [], "companies": [], "type": ""},
        )
        display_name = email.sender.partition("<")[0].strip().strip('"')
        # The From header is the sender's own name; the model's reading is the fallback.
        if "@" in display_name:
            display_name = ""
        contact["name"] = display_name or contact["name"] or facts.contact_name
        contact["type"] = "recruiter"
        contact["source"] = "gmail"
        contact["phones"] = _distinct(
            [*contact["phones"], *find_phones(email.body_preview)]
        )
        contact["companies"] = _distinct(
            [*contact["companies"], facts.company.strip(), facts.via_agency.strip()]
        )
        contact["last_contact_at"] = max(
            contact.get("last_contact_at", ""), _iso(email.received_at)
        )
        contact["last_subject"] = email.subject[:120]
    return contacts
