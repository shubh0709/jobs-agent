"""The whole daily run, in order: applications from Gmail, roles from job feeds, the Today tab.

Dependencies are passed in, so a laptop run, the Lambda function and the tests share this code.
Each step saves its own results, so a failure in a later step loses nothing from earlier ones.
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from agent.alerts import leads_from
from agent.calls import who_is
from agent.careers import (
    companies_from_tab,
    discover_companies,
    managed_companies,
    open_roles,
    read_roles,
)
from agent.drafts import add_drafts
from agent.extract import MailFacts
from agent.marks import CLOSED_KIND, INTERVIEWED_KIND
from agent.pipeline import run_tracker
from agent.profile import Profile
from agent.schemas import Email
from agent.sheet_view import (
    done_keys,
    queue_done_keys,
    sync_calls,
    sync_queue,
    sync_tabs,
    sync_today,
)
from agent.sheets_client import SheetsClient
from agent.store import ID, KIND, Store
from agent.today import build_actions
from agent.tracker import company_key, merge_applications

OWNER_TIMEZONE = ZoneInfo("Asia/Kolkata")
TRACK_DAYS = 2  # mail window per run; mail already read by the model is skipped
ROLE_MAX_AGE_DAYS = 30
DONE_KIND = "action_done"
SNAPSHOT_KIND = "today"
LEAD_KIND = "lead"
STATUS_KIND = "status"
QUEUE_DAYS = 7  # how long an unanswered lead stays in the queue


def _records(store: Store, kind: str) -> dict[str, dict[str, Any]]:
    return {
        record[ID]: {k: v for k, v in record.items() if k not in (KIND, ID)}
        for record in store.list(kind)
    }


def mark_checked(
    store: Store, now: datetime, *, mail: bool = False, roles: bool = False
) -> None:
    """Record when mail and career sites were last checked. The time of the check before the
    latest one is kept too: a role first seen after it is "new since the last check"."""
    status = {
        k: v
        for k, v in (store.get(STATUS_KIND, "latest") or {}).items()
        if k not in (KIND, ID)
    }
    if roles:
        status["previous_roles_checked_at"] = status.get("roles_checked_at", "")
        status["roles_checked_at"] = now.isoformat()
    if mail:
        status["mail_checked_at"] = now.isoformat()
    store.put(STATUS_KIND, "latest", status)


def run_roles(
    *,
    http,
    store: Store,
    sheets: SheetsClient,
    now: datetime,
    profile: Profile | None = None,
    templates: dict[str, str] | None = None,
    progress: Callable[[str, str], None] | None = None,
) -> dict[str, Any]:
    """Read only the career-site feeds and rebuild the action list. No mail is read and no
    model is called, so it is quick and free: for a second look later in the day."""
    today = now.astimezone(OWNER_TIMEZONE).date()
    read = read_roles(
        http,
        store,
        today,
        max_age_days=ROLE_MAX_AGE_DAYS,
        dry_run=False,
        now=now,
        progress=progress,
    )
    if progress:
        progress("today", "Rebuilding the Today list from saved roles")
    actions = refresh_today(store, sheets, today, profile, templates or {})
    mark_checked(store, now, roles=True)
    if progress:
        progress("save", f"Saved {len(actions)} actions and the latest check time")
    return {
        "date": today.isoformat(),
        "companies_read": len(read["per_company"]),
        "open_roles": len(open_roles(read["roles"], today)),
        "new_roles": len(read["new"]),
        "feed_errors": read["errors"],
        "actions": len(actions),
    }


def fold_applied(
    store: Store, applications: dict[str, dict[str, Any]], now: datetime
) -> dict[str, dict[str, Any]]:
    """Add the roles the owner marked as applied (on the dashboard) to the application records,
    as if a confirmation mail had arrived, so they are tracked and followed up like the rest."""
    applied = _records(store, "applied")
    if not applied:
        return applications
    pairs = [
        (
            Email(
                id=f"manual:{role_id}",
                thread_id=f"manual:{role_id}",
                sender="",
                subject=f"Applied ({record.get('via') or 'direct'}), marked by you",
                received_at=datetime.fromisoformat(record["at"]),
            ),
            MailFacts(
                is_hiring_related=True,
                kind="application_received",
                company=record["company"],
                role=record["title"],
            ),
        )
        for role_id, record in applied.items()
    ]
    merged = merge_applications(applications, pairs, [], now)
    for key, application in merged.items():
        store.put("application", key, application)
    return merged


def _same_job(item: dict[str, Any]) -> tuple[str, str]:
    """What makes an alert lead and a role from a company feed the same job."""
    title = "".join(ch for ch in item.get("title", "").lower() if ch.isalnum())
    return company_key(item.get("company", "")), title


def refresh_today(
    store: Store,
    sheets: SheetsClient,
    today,
    profile: Profile | None,
    templates: dict[str, str],
) -> list[dict[str, Any]]:
    """Record what the owner ticked as done, rebuild the action list and rewrite the tab."""
    done = set(_records(store, DONE_KIND))
    for key in done_keys(sheets) - done:
        store.put(DONE_KIND, key, {"on": today.isoformat()})
        done.add(key)
    actions = build_actions(
        _records(store, "application"),
        _records(store, "role"),
        today,
        done,
        _records(store, CLOSED_KIND),
        _records(store, INTERVIEWED_KIND),
    )
    if profile:
        names = {
            address: c.get("name", "")
            for address, c in _records(store, "contact").items()
        }
        actions = add_drafts(actions, profile, templates, names)
    sync_today(sheets, actions)
    for key in queue_done_keys(sheets) - done:
        store.put(DONE_KIND, key, {"on": today.isoformat()})
        done.add(key)
    since = (today - timedelta(days=QUEUE_DAYS)).isoformat()
    # A job the Roles list already has (same company and title) is not queued a second time.
    listed = {_same_job(role) for role in _records(store, "role").values()}
    queue = sorted(
        (
            lead
            for lead in (
                {**lead, "id": lead_id}
                for lead_id, lead in _records(store, LEAD_KIND).items()
            )
            if lead["received"] >= since
            and f"lead:{lead['id']}" not in done
            and _same_job(lead) not in listed
        ),
        key=lambda lead: (lead["received"], lead["company"]),
        reverse=True,
    )
    sync_queue(sheets, queue)
    contacts, calls = _records(store, "contact"), _records(store, "call")
    logged = sorted(calls.items(), key=lambda item: item[1]["at"], reverse=True)
    sync_calls(
        sheets,
        [
            {**call, "id": call_id, "known": who_is(call["number"], contacts, calls)}
            for call_id, call in logged
        ],
    )
    # The same lists, stored for the dashboard to read.
    store.put(
        SNAPSHOT_KIND,
        "latest",
        {"date": today.isoformat(), "actions": actions, "queue": queue},
    )
    return actions


def run_daily(
    *,
    gmail,
    extractor,
    http,
    store: Store,
    sheets: SheetsClient,
    now: datetime,
    profile: Profile | None = None,
    templates: dict[str, str] | None = None,
    extra_companies: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Run every step and return counts for the log."""
    today = now.astimezone(OWNER_TIMEZONE).date()

    tracked = run_tracker(
        gmail, extractor, store, days=TRACK_DAYS, now=now, dry_run=False
    )
    applications = fold_applied(store, tracked["applications"], now)
    sync_tabs(sheets, applications, tracked["contacts"])
    leads = leads_from(tracked["emails"])
    new_leads = sum(
        # The store sets the id itself, so it is left out of the saved record.
        store.add_if_new(
            LEAD_KIND, lead_id, {k: v for k, v in lead.items() if k != "id"}
        )
        for lead_id, lead in leads.items()
    )

    companies = managed_companies(
        store, companies_from_tab(sheets.read_tab("Companies")), extra_companies or []
    )
    discover_companies(http, store, companies, today, dry_run=False)
    read = read_roles(
        http, store, today, max_age_days=ROLE_MAX_AGE_DAYS, dry_run=False, now=now
    )

    actions = refresh_today(store, sheets, today, profile, templates or {})
    mark_checked(store, now, mail=True, roles=True)
    return {
        "date": today.isoformat(),
        "mail_fetched": tracked["fetched"],
        "mail_read_by_model": tracked["read_by_model"],
        "model_failed": tracked["model_failed"],
        "applications": len(tracked["applications"]),
        "contacts": len(tracked["contacts"]),
        "companies_read": len(read["per_company"]),
        "open_roles": len(open_roles(read["roles"], today)),
        "new_roles": len(read["new"]),
        "feed_errors": read["errors"],
        "actions": len(actions),
        "new_leads": new_leads,
    }
