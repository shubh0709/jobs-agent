"""Local dashboard page and API adapter.

The local server in ``scripts/local.py`` uses this module for the company and application
endpoints. It owns the session checks and record updates; the local server allowlists the active
API surface.
"""

import base64
import hashlib
import hmac
import json
import os
import re
import time
import tomllib
import zipfile
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qs

import boto3

from agent.asks import ASK_KIND, STATUSES, new_ask, nudges, same_person
from agent.calls import new_call, who_is
from agent.company_import import rows_from_upload
from agent.company_keys import company_key
from agent.marks import (
    AUTO_CLOSE_AFTER_DAYS,
    CLOSED_KIND,
    FOLLOW_UP_AFTER_DAYS,
    INTERVIEWED_KIND,
    REASONS,
    application_of,
    follow_up_due,
    in_force,
)
from agent.resume_files import parse_resume
from agent.store import ID, KIND, open_store

SESSION_DAYS = 30
COOKIE = "session"
PAGE = Path(__file__).with_name("dashboard.html")
TEMPLATES = Path(__file__).with_name("templates.toml")


def _nudge_template() -> str:
    """The owner's wording for a referral nudge, or "" to use the built-in one."""
    try:
        with TEMPLATES.open("rb") as file:
            return str(tomllib.load(file).get("referral_nudge", "")).strip()
    except (OSError, tomllib.TOMLDecodeError):
        return ""


THREAD_LINK = "https://mail.google.com/mail/u/0/#all/"
LOGIN = """<!doctype html><meta name=viewport content="width=device-width,initial-scale=1">
<title>Jobs</title><body style="font-family:system-ui;max-width:20rem;margin:15vh auto;padding:1rem">
<h2>Sign in</h2>{note}<form method=post action=/login>
<input name=username placeholder=Username autocomplete=username style="width:100%;padding:.6rem;margin:.3rem 0">
<input name=password type=password placeholder=Password autocomplete=current-password style="width:100%;padding:.6rem;margin:.3rem 0">
<button style="width:100%;padding:.6rem;margin-top:.5rem">Sign in</button></form>"""


def _parameters(env, ssm=None) -> dict[str, str]:
    if env.get("LOCAL_MODE") == "1":
        return {"dashboard-secret": env["DASHBOARD_SECRET"]}
    prefix = env["PARAM_PREFIX"].rstrip("/")
    names = [f"{prefix}/dashboard-login", f"{prefix}/dashboard-secret"]
    found = (ssm or boto3.client("ssm")).get_parameters(
        Names=names, WithDecryption=True
    )
    return {p["Name"].rsplit("/", 1)[-1]: p["Value"] for p in found["Parameters"]}


def _sign(secret: str, expiry: int) -> str:
    return hmac.new(secret.encode(), str(expiry).encode(), hashlib.sha256).hexdigest()


def make_session(secret: str, now: float) -> str:
    expiry = int(now) + SESSION_DAYS * 86400
    return f"{expiry}.{_sign(secret, expiry)}"


def session_ok(value: str, secret: str, now: float) -> bool:
    expiry, _, signature = value.partition(".")
    if not secret or not expiry.isdigit() or int(expiry) < now:
        return False
    return hmac.compare_digest(signature, _sign(secret, int(expiry)))


def _cookie(event: dict) -> str:
    for item in event.get("cookies") or []:
        name, _, value = item.partition("=")
        if name == COOKIE:
            return value
    return ""


def _body(event: dict) -> str:
    raw = event.get("body") or ""
    return base64.b64decode(raw).decode() if event.get("isBase64Encoded") else raw


def _reply(status: int, body, content_type="application/json", **headers) -> dict:
    if content_type == "application/json":
        body = json.dumps(body)
    return {
        "statusCode": status,
        "headers": {
            "content-type": content_type,
            "cache-control": "no-store",
            **headers,
        },
        "body": body,
    }


def _records(store, kind):
    return {
        r[ID]: {k: v for k, v in r.items() if k not in (KIND, ID)}
        for r in store.list(kind)
    }


def _pipeline(
    applications: dict,
    notes: dict,
    applied: dict | None = None,
    today: str = "",
    closed: dict | None = None,
    interviewed: dict | None = None,
) -> list[dict]:
    """One row per application, most urgent first; the mail history is left out.

    A row is closed when the owner closed it, when it was rejected, or when it has been quiet
    for three weeks. A closed row asks for nothing.

    A role the owner marked as applied shows at once: on its company's row if there is one,
    otherwise as a row of its own until the next run folds it into the records.
    """
    applied, closed, interviewed = applied or {}, closed or {}, interviewed or {}
    marked: dict[str, list[dict]] = {}
    for record in applied.values():
        marked.setdefault(record.get("company_key", ""), []).append(record)
    rows = []
    for key, app in applications.items():
        if app.get("reply_needed"):
            action = "Reply"
        elif app.get("follow_up_due"):
            action = "Follow up"
        else:
            action = ""
        latest = app.get("last_inbound_at", "")
        shut = _closed_state(closed.get(key), latest, app)
        # The interview has taken place: the owner said so, or its date has passed.
        mark = interviewed.get(key)
        said = mark.get("on", "") if in_force(mark, latest) else ""
        passed = (
            app.get("last_event_date", "")
            if app.get("stage") == "interview" and not app.get("next_event_date")
            else ""
        )
        if said and today:
            action = (
                "Follow up" if follow_up_due(said, date.fromisoformat(today)) else ""
            )
        if shut:
            action = ""
        stages = app.get("role_stages") or {}
        events = app.get("events") or [{}]
        threads = [e.get("thread_id", "") for e in events if e.get("thread_id")]
        threads = [thread for thread in threads if not thread.startswith("manual:")]
        roles = [{"title": r, "stage": s} for r, s in stages.items()] or [
            {"title": r, "stage": ""} for r in app.get("roles", [])
        ]
        known_titles = {role["title"].split(" (job ")[0] for role in roles}
        for record in marked.pop(key, []):
            if record["title"] not in known_titles:
                roles.append(
                    {"title": record["title"], "stage": "application_received"}
                )
        rows.append(
            {
                "key": key,
                "action": action,
                "company": app["company"],
                "stage": app["stage"],
                "waiting_on": "nobody"
                if shut
                else "them"
                if said
                else app.get("waiting_on", ""),
                "quiet_days": app.get("quiet_days", 0),
                "next_date": app.get("next_event_date", ""),
                "roles": roles,
                "via": app.get("via_agency", []),
                "last_mail": app.get("last_inbound_at", "")[:10],
                "closed": shut,
                "interviewed": said or passed,
                "interviewed_by_me": bool(said),
                "next_step": app.get("next_step", ""),
                "contacts": [c for c in app.get("contacts", []) if c],
                "link": THREAD_LINK + threads[-1] if threads else "",
                "mails": len(threads),
                "note": notes.get(f"application:{key}", {}).get("text", ""),
            }
        )
    for key, records in marked.items():  # applied, and no record for the company yet
        first = min(records, key=lambda r: r["at"])
        quiet = (
            (date.fromisoformat(today) - date.fromisoformat(first["on"])).days
            if today
            else 0
        )
        shut = _closed_state(
            closed.get(key),
            max(r["at"] for r in records),
            {"stale": quiet > AUTO_CLOSE_AFTER_DAYS},
        )
        rows.append(
            {
                "key": key,
                "action": ""
                if shut
                else "Follow up"
                if FOLLOW_UP_AFTER_DAYS <= quiet <= AUTO_CLOSE_AFTER_DAYS
                else "",
                "closed": shut,
                "interviewed": "",
                "interviewed_by_me": False,
                "company": first["company"],
                "stage": "application_received",
                "waiting_on": "them",
                "quiet_days": quiet,
                "next_date": "",
                "roles": [
                    {"title": r["title"], "stage": "application_received"}
                    for r in records
                ],
                "via": [],
                "last_mail": first["on"],
                "next_step": f"Applied {first['on']} ({first.get('via') or 'direct'})",
                "contacts": [],
                "link": "",
                "job_link": first.get("url", ""),
                "mails": 0,
                "note": notes.get(f"application:{key}", {}).get("text", ""),
            }
        )
    order = {"Reply": 0, "Follow up": 1, "": 2}
    rows.sort(key=lambda r: r["last_mail"], reverse=True)
    rows.sort(key=lambda r: 3 if r["closed"] else order[r["action"]])
    return rows


def _closed_state(mark: dict | None, last_mail_at: str, app: dict) -> dict | None:
    """Why a row is closed, or None while it is live. `by_me` rows can be re-opened."""
    if in_force(mark, last_mail_at):
        return {
            "reason": mark.get("reason", ""),
            "on": mark.get("on", ""),
            "by_me": True,
        }
    if app.get("stage") == "rejection":
        return {"reason": "rejected", "on": "", "by_me": False}
    if app.get("stage") == "offer":
        return {"reason": "offer", "on": "", "by_me": False}
    if app.get("stale"):
        days = AUTO_CLOSE_AFTER_DAYS
        return {"reason": f"no response in {days} days", "on": "", "by_me": False}
    return None


def _last_mail_at(store, key: str) -> str | None:
    """When the application last heard from the company; None if there is no such application."""
    app = store.get("application", key)
    if app:
        return app.get("last_inbound_at", "")
    times = [
        r["at"]
        for r in store.list("applied")
        if r.get("company_key") == key and "at" in r
    ]
    return max(times) if times else None


def _hidden_by_marks(action: dict, applications: dict, closed: dict, interviewed: dict):
    """True for a stored action about an application the owner has since closed, or a request
    to reply to a company whose interview the owner has since marked as done."""
    key = application_of(action.get("key", ""))
    if not key:
        return False
    latest = applications.get(key, {}).get("last_inbound_at", "")
    if in_force(closed.get(key), latest):
        return True
    return action["key"].startswith("reply:") and in_force(interviewed.get(key), latest)


def _call_backs(calls: dict, done: set) -> list[dict]:
    """A Today action for each logged call the owner marked as needing a call back."""
    actions = []
    for call_id, call in sorted(calls.items(), reverse=True):
        key = f"call:{call_id}"
        if call.get("callback") and key not in done:
            actions.append(
                {
                    "key": key,
                    "type": "Call back",
                    "company": call.get("company")
                    or call.get("name")
                    or call["number"],
                    "what": " ".join(
                        p for p in (call.get("name", ""), call["number"]) if p
                    ),
                    "why": call.get("note") or f"Call logged {call['at'][:10]}",
                    "contact": call["number"],
                    "link": f"tel:+91{call['number']}",
                    "draft": "",
                    "find_people": "",
                }
            )
    return actions


def _coverage(companies: dict) -> dict:
    """How many companies have a job feed the system can read, and the ones that do not."""
    missing = [
        {
            "name": c.get("name", key),
            "tier": c.get("tier", ""),
            "careers_url": c.get("careers_url", ""),
            "connection": c.get("connection", ""),
            "system": (c.get("recipe") or {}).get("system", "unknown"),
        }
        for key, c in companies.items()
        if not c.get("readable")  # set when the company's feed was last looked for
    ]
    missing.sort(key=lambda c: (c["tier"] or "Z", c["name"].lower()))
    return {"total": len(companies), "missing": missing}


def _done_list(done_records: dict, today: str, days: int = 7) -> list[dict]:
    """What the owner marked done in the last few days, newest first, for the Done section."""
    then = date.fromisoformat(today) - timedelta(days=days)
    recent = [
        {
            "key": key,
            **{k: record.get(k, "") for k in ("on", "type", "company", "what", "how")},
        }
        for key, record in done_records.items()
        if record.get("on", "") >= then.isoformat()
    ]
    return sorted(recent, key=lambda item: item["on"], reverse=True)


def handler(event, context, env=os.environ, store=None, lambda_client=None, now=None):
    now = now if now is not None else time.time()
    http = event.get("requestContext", {}).get("http", {})
    method, path = http.get("method", "GET"), event.get("rawPath", "/")
    params = _parameters(env)
    secret = params.get("dashboard-secret", "")

    if method == "POST" and path == "/login":
        form = {k: v[0] for k, v in parse_qs(_body(event)).items()}
        given = f"{form.get('username', '')}:{form.get('password', '')}"
        expected = params.get("dashboard-login", "")
        if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
            time.sleep(1)  # slow down guessing
            note = "<p style='color:#b00'>Wrong username or password.</p>"
            return _reply(403, LOGIN.format(note=note), "text/html")
        cookie = (
            f"{COOKIE}={make_session(secret, now)}; Max-Age={SESSION_DAYS * 86400}; "
            "Path=/; HttpOnly; Secure; SameSite=Strict"
        )
        return {
            "statusCode": 303,
            "headers": {"location": "/"},
            "cookies": [cookie],
            "body": "",
        }

    if not session_ok(_cookie(event), secret, now):
        if path.startswith("/api/"):
            return _reply(401, {"error": "sign in"})
        return _reply(200, LOGIN.format(note=""), "text/html")

    if method == "GET" and path == "/":
        return _reply(200, PAGE.read_text(), "text/html")

    store = store or open_store(env)
    today = time.strftime("%Y-%m-%d", time.gmtime(now))

    if method == "GET" and path in ("/api/today", "/api/data"):
        snapshot = store.get("today", "latest") or {"date": "", "actions": []}
        done_records = _records(store, "action_done")
        done = set(done_records)
        calls = _records(store, "call")
        snoozes = {
            key: record
            for key, record in _records(store, "snooze").items()
            if record.get("until", "") > today
        }
        applications = _records(store, "application")
        closed = _records(store, CLOSED_KIND)
        interviewed = _records(store, INTERVIEWED_KIND)
        actions = [
            a
            for a in snapshot["actions"]
            if a["key"] not in done
            and a["key"] not in snoozes
            and not _hidden_by_marks(a, applications, closed, interviewed)
        ]
        queue = [q for q in snapshot.get("queue", []) if f"lead:{q['id']}" not in done]
        reply = {
            "date": snapshot["date"],
            "actions": actions,
            "queue": queue,
            "done": len(done),
        }
        status = store.get("status", "latest") or {}
        reply["status"] = {k: v for k, v in status.items() if k not in (KIND, ID)}
        if path == "/api/data":
            contacts = _records(store, "contact")
            call_backs = [
                a for a in _call_backs(calls, done) if a["key"] not in snoozes
            ]
            asks = _records(store, ASK_KIND)
            waiting = [
                a
                for a in nudges(
                    asks, done, date.fromisoformat(today), _nudge_template()
                )
                if a["key"] not in snoozes
            ]
            reply["actions"] = call_backs + actions + waiting
            reply["asks"] = sorted(
                ({"id": ask_id, **ask} for ask_id, ask in asks.items()),
                key=lambda ask: ask.get("touched", ""),
                reverse=True,
            )
            reply["snoozed"] = sorted(
                (
                    {
                        "key": key,
                        **{
                            k: r.get(k, "")
                            for k in ("until", "type", "company", "what")
                        },
                    }
                    for key, r in snoozes.items()
                ),
                key=lambda item: item["until"],
            )
            reply["done_list"] = _done_list(done_records, today)
            reply["pipeline"] = _pipeline(
                applications,
                _records(store, "note"),
                _records(store, "applied"),
                today,
                closed,
                interviewed,
            )
            reply["coverage"] = _coverage(_records(store, "company"))
            notes = _records(store, "note")
            reply["recruiters"] = sorted(
                (
                    {**c, "note": notes.get(f"contact:{address}", {}).get("text", "")}
                    for address, c in contacts.items()
                ),
                key=lambda c: c.get("last_contact_at", ""),
                reverse=True,
            )
        return _reply(200, reply)

    if method == "GET" and path == "/api/roles":
        roles = _records(store, "role")
        attempts = _records(store, "application_attempt")
        applied_ids = set(_records(store, "applied"))
        latest = max((r.get("last_seen", "") for r in roles.values()), default="")
        listed = [
            {
                "id": role_id,
                "applied": role_id in applied_ids,
                "attempt_status": attempts.get(role_id, {}).get("status", ""),
                "attempt_error": attempts.get(role_id, {}).get("error", ""),
                "resume_version_id": attempts.get(role_id, {}).get("resume_version_id", ""),
                "match_percent": attempts.get(role_id, {}).get("match_percent", ""),
                "resume_format": attempts.get(role_id, {}).get("resume_format", ""),
                "pending_questions": attempts.get(role_id, {}).get("pending", []),
                **{
                    k: r.get(k, "")
                    for k in (
                        "company",
                        "tier",
                        "title",
                        "location",
                        "url",
                        "posted",
                        "connection",
                        "first_seen_at",
                        "searched_at",
                    )
                },
            }
            for role_id, r in roles.items()
            if r.get("last_seen") == latest or r.get("source") == "direct"
        ]
        listed.sort(key=lambda r: (r["posted"], r["searched_at"]), reverse=True)
        return _reply(200, {"read_on": latest, "searched_at": (store.get("status", "latest") or {}).get("roles_checked_at", ""), "roles": listed})

    if method == "GET" and path == "/api/tracker":
        roles = _records(store, "role")
        attempts = _records(store, "application_attempt")
        outcomes = _records(store, "job_tracker")
        applied = _records(store, "applied")
        history = sorted(
            store.list("application_history"),
            key=lambda row: row.get("completed_at", ""),
            reverse=True,
        )
        latest_history = {}
        for item in history:
            latest_history.setdefault(item.get("role_id", ""), item)
        rows = []
        for role_id in set(roles) | set(attempts) | set(outcomes) | set(applied) | set(latest_history):
            role = roles.get(role_id, {})
            attempt = attempts.get(role_id, {})
            outcome = outcomes.get(role_id, {})
            applied_record = applied.get(role_id, {})
            past = latest_history.get(role_id, {})
            app_status = str(past.get("application_status", "") or attempt.get("status", "")).lower()
            if applied_record or app_status in ("applied", "submitted", "submit clicked"):
                status = "applied"
            elif outcome.get("status") in ("rejected", "pending", "applied"):
                status = outcome["status"]
            elif any(word in app_status for word in ("reject", "declin")):
                status = "rejected"
            elif app_status in ("queued", "working", "review", "needs review", "pending", "resume attached"):
                status = "pending"
            elif app_status:
                status = "prepared"
            else:
                status = "not applied"
            requirements = attempt.get("missing_requirements", []) or past.get("missing_requirements", [])
            reason = outcome.get("reason", "")
            if status == "rejected" and not reason:
                reason = attempt.get("rejection_reason", "") or past.get("rejection_reason", "")
            rows.append({
                "id": role_id,
                "company": role.get("company") or past.get("company") or attempt.get("company", ""),
                "title": role.get("title") or past.get("title") or attempt.get("title", ""),
                "location": role.get("location", ""),
                "posted": role.get("posted", ""),
                "url": role.get("url") or past.get("url") or attempt.get("url", ""),
                "status": status,
                "reason_category": outcome.get("reason_category", ""),
                "reason": reason,
                "missing_requirements": requirements,
                "match_percent": attempt.get("match_percent", past.get("resume_match_percent")),
                "updated_at": outcome.get("updated_at", ""),
                "applied_at": applied_record.get("at") or past.get("applied_at", ""),
                "attempt_status": attempt.get("status", ""),
            })
        rows.sort(key=lambda row: (row["updated_at"] or row["applied_at"], row["company"].casefold(), row["title"].casefold()), reverse=True)
        return _reply(200, {"rows": rows})

    if method == "POST" and path == "/api/tracker/status":
        data = json.loads(_body(event) or "{}")
        role_id = str(data.get("id", ""))[:300]
        status_value = str(data.get("status", ""))
        reason_category = str(data.get("reason_category", ""))[:80]
        reason = str(data.get("reason", "")).strip()[:1000]
        if not role_id or status_value not in ("pending", "rejected", "applied"):
            return _reply(400, {"error": "Choose a job and a supported tracker status."})
        if status_value == "rejected" and not reason:
            return _reply(400, {"error": "Add the rejection reason before saving this job as rejected."})
        if status_value == "rejected" and reason_category not in ("experience", "skills", "location", "compensation", "role closed", "work authorization", "other"):
            return _reply(400, {"error": "Choose a rejection reason category."})
        store.put("job_tracker", role_id, {"status": status_value, "reason_category": reason_category if status_value == "rejected" else "", "reason": reason if status_value == "rejected" else "", "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(now))})
        return _reply(200, {"ok": True})

    if method == "GET" and path == "/api/companies":
        companies = _records(store, "company")
        return _reply(200, {"companies": [
            {"key": key, "name": c.get("name", key), "tier": c.get("tier", "B"),
             "careers_url": c.get("careers_url", ""), "active": c.get("active", True),
             "readable": c.get("readable", False), "last_read_on": c.get("last_read_on", "")}
            for key, c in sorted(companies.items(), key=lambda item: item[1].get("name", item[0]).casefold())]})

    if method == "POST" and path in ("/api/company", "/api/companies/import"):
        data = json.loads(_body(event) or "{}")
        if path.endswith("/import"):
            try:
                entries = rows_from_upload(str(data.get("filename", "")), str(data.get("content", "")))
            except (ValueError, KeyError, OSError, UnicodeError, zipfile.BadZipFile) as error:
                return _reply(400, {"error": str(error)})
        else:
            entries = [data]
        if len(entries) > 1000:
            return _reply(400, {"error": "Import at most 1000 companies at a time."})
        changed = 0
        for entry in entries:
            name = str(entry.get("name", "")).strip()[:120]
            key = company_key(name)
            tier = str(entry.get("tier", "B")).upper()
            if not key or tier not in ("A", "B", "C"):
                if len(entries) == 1:
                    return _reply(400, {"error": "Enter a company name and tier A, B or C."})
                continue
            existing = store.get("company", key) or {}
            active = entry.get("active", existing.get("active", True))
            if not isinstance(active, bool):
                return _reply(400, {"error": "Active must be true or false."})
            store.put("company", key, {
                **{k: v for k, v in existing.items() if k not in (KIND, ID)},
                "name": name, "tier": tier, "active": active,
                "careers_url": str(entry.get("careers_url", existing.get("careers_url", ""))).strip()[:500],
            })
            changed += 1
        return _reply(200, {"ok": True, "changed": changed})

    if method == "POST" and path == "/api/company/active":
        data = json.loads(_body(event) or "{}")
        key = str(data.get("key", ""))
        active = data.get("active")
        record = store.get("company", key)
        if not record or not isinstance(active, bool):
            return _reply(400, {"error": "Choose an existing company and an active state."})
        store.put("company", key, {**{k: v for k, v in record.items() if k not in (KIND, ID)}, "active": active})
        return _reply(200, {"ok": True})

    if method == "GET" and path == "/api/application-settings":
        saved = store.get("application_settings", "current") or {}
        resume = store.get("profile", "resume") or {}
        return _reply(200, {"answer_doc_url": saved.get("answer_doc_url", ""),
                            "max_concurrent_jobs": saved.get("max_concurrent_jobs", 3),
                            "allow_confirmed_submit": saved.get("allow_confirmed_submit", False),
                            "isolated_google_email": saved.get("isolated_google_email", ""),
                            "answer_file_name": (store.get("application_answers", "current") or {}).get("filename", ""),
                            "resume_url": saved.get("resume_url", ""),
                            **{key: saved.get(key, "") for key in ("name", "email", "phone", "linkedin_url", "portfolio_url", "github_url")},
                            "resume_name": resume.get("filename", ""),
                            "resume_has_text": bool(resume.get("text")),
                            "resume_has_file": bool(resume.get("content"))})

    if method == "POST" and path == "/api/application-settings":
        data = json.loads(_body(event) or "{}")
        saved = store.get("application_settings", "current") or {}
        record = {k: v for k, v in saved.items() if k not in (KIND, ID)}
        for field, pattern in (
            ("answer_doc_url", r"https://docs\.google\.com/document/d/[A-Za-z0-9_-]+"),
            ("resume_url", r"https://(?:drive\.google\.com/file/d|docs\.google\.com/document/d)/[A-Za-z0-9_-]+"),
        ):
            if field in data:
                value = str(data[field]).strip()
                if value and not re.match(pattern, value):
                    return _reply(400, {"error": f"Enter a valid Google Drive link for {field}."})
                record[field] = value[:500]
        for field in ("name", "email", "phone", "linkedin_url", "portfolio_url", "github_url"):
            if field in data:
                record[field] = str(data[field]).strip()[:300]
        if "isolated_google_email" in data:
            email = str(data["isolated_google_email"]).strip().lower()
            if email and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
                return _reply(400, {"error": "Enter a valid Google email for isolated Chrome."})
            record["isolated_google_email"] = email[:254]
        if "allow_confirmed_submit" in data:
            if not isinstance(data["allow_confirmed_submit"], bool):
                return _reply(400, {"error": "Choose whether confirmed submission is enabled."})
            record["allow_confirmed_submit"] = data["allow_confirmed_submit"]
        if "max_concurrent_jobs" in data:
            count = data["max_concurrent_jobs"]
            if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 10:
                return _reply(400, {"error": "Choose 1 to 10 concurrent jobs."})
            record["max_concurrent_jobs"] = count
        store.put("application_settings", "current", record)
        return _reply(200, {"ok": True})

    if method == "POST" and path == "/api/resume/upload":
        data = json.loads(_body(event) or "{}")
        filename = str(data.get("filename", ""))[:150]
        try:
            text, suffix = parse_resume(filename, str(data.get("content", "")))
        except (ValueError, OSError, KeyError, UnicodeError, ImportError, zipfile.BadZipFile) as error:
            return _reply(400, {"error": str(error)})
        store.put("profile", "resume", {"text": text, "filename": filename,
                                         "format": suffix, "content": data["content"]})
        settings = store.get("application_settings", "current") or {}
        store.put("application_settings", "current", {
            **{k: v for k, v in settings.items() if k not in (KIND, ID)},
            "resume_url": "",
        })
        return _reply(200, {"ok": True, "filename": filename, "characters": len(text)})

    if method == "GET" and path == "/api/resume-version":
        version_id = (event.get("queryStringParameters") or {}).get("id", "")
        version = store.get("resume_version", version_id)
        if not version:
            return _reply(404, {"error": "Resume version not found."})
        return _reply(200, {"id": version_id, **{k: v for k, v in version.items() if k not in (KIND, ID)}})

    if method == "POST" and path == "/api/resume-version/upload":
        from agent.resume_versions import snapshot_uploaded
        data = json.loads(_body(event) or "{}")
        role_id = str(data.get("id", ""))[:300]
        role = store.get("role", role_id)
        if not role:
            return _reply(404, {"error": "That role is no longer in the list."})
        filename = str(data.get("filename", ""))[:150]
        try:
            text, suffix = parse_resume(filename, str(data.get("content", "")))
            if not hasattr(store, "location") and len(data["content"]) > 330_000:
                raise ValueError("Resume file must be under 250 KB for DynamoDB storage")
        except (ValueError, OSError, KeyError, UnicodeError, ImportError, zipfile.BadZipFile) as error:
            return _reply(400, {"error": str(error)})
        version = snapshot_uploaded(store, role, {"text": text, "filename": filename,
                                                  "format": suffix, "content": data["content"]})
        attempt = store.get("application_attempt", role_id) or {}
        store.put("application_attempt", role_id, {
            **{k: v for k, v in attempt.items() if k not in (KIND, ID)},
            "resume_version_id": version["id"], "resume_format": suffix,
            "status": "resume attached"})
        return _reply(200, {"ok": True, "resume_version_id": version["id"]})

    if method == "POST" and path == "/api/answers/upload":
        data = json.loads(_body(event) or "{}")
        filename = str(data.get("filename", ""))[:150]
        try:
            text, _ = parse_resume(filename, str(data.get("content", "")))
        except (ValueError, OSError, KeyError, UnicodeError, ImportError, zipfile.BadZipFile) as error:
            return _reply(400, {"error": str(error)})
        store.put("application_answers", "current", {"text": text, "filename": filename})
        settings = store.get("application_settings", "current") or {}
        store.put("application_settings", "current", {
            **{k: v for k, v in settings.items() if k not in (KIND, ID)},
            "answer_doc_url": "",
        })
        return _reply(200, {"ok": True, "filename": filename})

    if method == "POST" and path == "/api/done":
        data = json.loads(_body(event) or "{}")
        key = str(data.get("key", ""))[:300]
        if not key:
            return _reply(400, {"error": "no key"})
        info = data.get("info") if isinstance(data.get("info"), dict) else {}
        shown = {k: str(info.get(k, ""))[:200] for k in ("type", "company", "what")}
        how = "dismissed" if data.get("dismissed") else "done"
        store.put("action_done", key, {"on": today, "how": how, **shown})
        return _reply(200, {"ok": True})

    if method == "POST" and path in ("/api/close", "/api/interviewed"):
        data = json.loads(_body(event) or "{}")
        key = str(data.get("key", ""))[:200]
        kind = CLOSED_KIND if path == "/api/close" else INTERVIEWED_KIND
        if data.get("undo"):
            store.delete(kind, key)
            return _reply(200, {"ok": True})
        latest = _last_mail_at(store, key) if key else None
        if latest is None:
            return _reply(404, {"error": "no such application"})
        mark = {"on": today, "last_mail_at": latest}
        if kind == CLOSED_KIND:
            reason = str(data.get("reason", ""))
            mark["reason"] = reason if reason in REASONS else "other"
        store.put(kind, key, mark)
        return _reply(200, {"ok": True})

    if method == "POST" and path == "/api/undo":
        key = str(json.loads(_body(event) or "{}").get("key", ""))[:300]
        if not key:
            return _reply(400, {"error": "no key"})
        store.delete("action_done", key)
        return _reply(200, {"ok": True})

    if method == "GET" and path == "/api/status":
        status = store.get("status", "latest") or {}
        return _reply(200, {k: v for k, v in status.items() if k not in (KIND, ID)})

    if method == "POST" and path in ("/api/snooze", "/api/unsnooze"):
        data = json.loads(_body(event) or "{}")
        key = str(data.get("key", ""))[:300]
        if not key:
            return _reply(400, {"error": "no key"})
        if path == "/api/unsnooze":
            store.delete("snooze", key)
            return _reply(200, {"ok": True})
        days = min(max(int(data.get("days", 1)), 1), 30)
        until = (date.fromisoformat(today) + timedelta(days=days)).isoformat()
        info = data.get("info") if isinstance(data.get("info"), dict) else {}
        shown = {k: str(info.get(k, ""))[:200] for k in ("type", "company", "what")}
        store.put("snooze", key, {"until": until, **shown})
        return _reply(200, {"ok": True, "until": until})

    if method == "POST" and path in ("/api/applied", "/api/unapplied"):
        data = json.loads(_body(event) or "{}")
        role_id = str(data.get("id", ""))[:300]
        if path == "/api/unapplied":
            store.delete("applied", role_id)
            store.delete("action_done", f"role:{role_id}")
            return _reply(200, {"ok": True})
        role = store.get("role", role_id)
        if role is None:
            return _reply(404, {"error": "That role is no longer in the list."})
        version_id = str(data.get("resume_version_id") or
                         (store.get("application_attempt", role_id) or {}).get("resume_version_id", ""))
        version = store.get("resume_version", version_id) if version_id else None
        if not version or version.get("role_id") != role_id or not (version.get("pdf_base64") or version.get("file_base64")):
            return _reply(409, {"error": "Attach the exact resume used for this role in Roles before marking it applied."})
        via = str(data.get("via", "direct"))[:40]
        record = {
            "company": role["company"],
            "company_key": role.get("company_key", ""),
            "title": role["title"],
            "url": role.get("url", ""),
            "via": via,
            "on": today,
            "at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(now)),
            "resume_version_id": version_id,
        }
        store.put("applied", role_id, record)
        history = [item for item in store.list("application_history")
                   if item.get("role_id") == role_id]
        if history:
            latest = max(history, key=lambda item: item.get("completed_at", ""))
            history_fields = {k: v for k, v in latest.items() if k not in (KIND, ID)}
            history_fields.update(application_status="applied", submitted_at=record["at"],
                                  applied_at=record["at"], marked_applied_via=via)
            store.put("application_history", latest[ID], history_fields)
        # Applied means it no longer belongs in the fresh lists.
        done = {
            "on": today,
            "type": "Applied",
            "company": role["company"],
            "what": role["title"],
        }
        store.put("action_done", f"role:{role_id}", done)
        return _reply(200, {"ok": True})

    if method == "POST" and path in ("/api/call/update", "/api/call/delete"):
        data = json.loads(_body(event) or "{}")
        call_id = str(data.get("id", ""))[:100]
        existing = store.get("call", call_id)
        if existing is None:
            return _reply(404, {"error": "That call was not found."})
        if path == "/api/call/delete":
            store.delete("call", call_id)
            store.delete("action_done", f"call:{call_id}")
            return _reply(200, {"ok": True})
        record = {k: v for k, v in existing.items() if k not in (KIND, ID)}
        for field, limit in (("name", 80), ("company", 80), ("note", 500)):
            if field in data:
                record[field] = str(data[field]).strip()[:limit]
        if "callback" in data:
            record["callback"] = bool(data["callback"])
        store.put("call", call_id, record)
        return _reply(200, {"ok": True})

    if method == "POST" and path == "/api/note":
        data = json.loads(_body(event) or "{}")
        kind, key = str(data.get("kind", "")), str(data.get("key", ""))[:200]
        if kind not in ("application", "contact") or not key:
            return _reply(
                400, {"error": "a note needs a kind (application or contact) and a key"}
            )
        store.put(
            "note",
            f"{kind}:{key}",
            {"text": str(data.get("text", ""))[:2000], "on": today},
        )
        return _reply(200, {"ok": True})

    if method == "POST" and path == "/api/run":
        # "roles" reads only the career-site feeds; anything else is the full daily run.
        what = json.loads(_body(event) or "{}").get("what")
        task = {"source": "dashboard", **({"task": "roles"} if what == "roles" else {})}
        client = lambda_client or boto3.client("lambda")
        client.invoke(
            FunctionName=env["DAILY_FUNCTION"],
            InvocationType="Event",
            Payload=json.dumps(task).encode(),
        )
        return _reply(202, {"ok": True})

    if method == "POST" and path in ("/api/draft", "/api/tailor"):
        data = json.loads(_body(event) or "{}")
        if path == "/api/draft":
            task = {"task": "draft", "key": str(data.get("key", ""))[:300]}
        else:
            task = {
                "task": "tailor",
                "id": str(data.get("id", ""))[:300],
                "description": str(data.get("description", ""))[:12000],
            }
        client = lambda_client or boto3.client("lambda")
        answer = client.invoke(
            FunctionName=env["DAILY_FUNCTION"],
            InvocationType="RequestResponse",
            Payload=json.dumps(task).encode(),
        )
        if answer.get("FunctionError"):
            return _reply(
                502, {"ok": False, "error": "That did not work. Please try again."}
            )
        return _reply(200, json.loads(answer["Payload"].read()))

    if method == "POST" and path in ("/api/ask", "/api/ask/update", "/api/ask/delete"):
        data = json.loads(_body(event) or "{}")
        if path == "/api/ask":
            try:
                ask_id, record = new_ask(
                    str(data.get("person", "")),
                    str(data.get("company", "")),
                    str(data.get("role", "")),
                    str(data.get("profile_url", "")),
                    int(now * 1000),
                    today,
                )
            except ValueError as error:
                return _reply(400, {"ok": False, "error": str(error)})
            who = same_person(record["person"], record["company"])
            for earlier in store.list(ASK_KIND):
                if same_person(earlier["person"], earlier["company"]) == who:
                    message = (
                        f"You already asked {earlier['person']} at {earlier['company']} "
                        f"on {earlier['on']} ({earlier['status']})."
                    )
                    return _reply(200, {"ok": False, "error": message})
            store.put(ASK_KIND, ask_id, record)
            return _reply(200, {"ok": True, "id": ask_id})
        ask_id = str(data.get("id", ""))
        record = store.get(ASK_KIND, ask_id)
        if not record:
            return _reply(404, {"ok": False, "error": "no such ask"})
        if path == "/api/ask/delete":
            store.delete(ASK_KIND, ask_id)
            return _reply(200, {"ok": True})
        record = {k: v for k, v in record.items() if k not in (KIND, ID)}
        if data.get("status") in STATUSES and data["status"] != record["status"]:
            record["status"], record["touched"] = data["status"], today
        if "note" in data:
            record["note"] = str(data["note"])[:500]
        store.put(ASK_KIND, ask_id, record)
        return _reply(200, {"ok": True})

    if path in ("/api/call", "/api/calls", "/api/lookup"):
        contacts, calls = _records(store, "contact"), _records(store, "call")
        if method == "POST" and path == "/api/call":
            data = json.loads(_body(event) or "{}")
            at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
            try:
                call_id, record = new_call(
                    str(data.get("number", "")),
                    str(data.get("name", "")),
                    str(data.get("company", "")),
                    str(data.get("note", "")),
                    at,
                )
            except ValueError as error:
                return _reply(400, {"error": str(error)})
            record["callback"] = bool(data.get("callback"))
            known = who_is(record["number"], contacts, calls)
            store.put("call", call_id, record)
            return _reply(200, {"ok": True, "known": known})
        if method == "GET" and path == "/api/lookup":
            number = (event.get("queryStringParameters") or {}).get("number", "")
            return _reply(200, {"known": who_is(number, contacts, calls)})
        if method == "GET":
            recent = sorted(
                calls.items(), key=lambda item: item[1]["at"], reverse=True
            )[:30]
            listed = [
                {**c, "id": call_id, "known": who_is(c["number"], contacts, calls)}
                for call_id, c in recent
            ]
            return _reply(200, {"calls": listed})
    return _reply(404, {"error": "not found"})
