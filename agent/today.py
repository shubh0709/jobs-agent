"""Build the short daily list of actions from applications and fresh roles. No model involved.

Each action has a stable key, so one the owner marks done stays done: a reply or follow-up key
includes the date of the mail it answers (a newer mail makes a new action), a role key is the
role itself.
"""

from datetime import date, timedelta
from typing import Any

from agent.marks import follow_up_due, in_force

INVITE, REPLY, TASK, PREPARE, FOLLOW_UP, ASK_REFERRAL, FIND_REFERRER = (
    "Interview invite",
    "Reply",
    "Complete task",
    "Prepare",
    "Follow up",
    "Ask referral",
    "Find referrer",
)
ORDER = [INVITE, REPLY, TASK, PREPARE, FOLLOW_UP, ASK_REFERRAL, FIND_REFERRER]
MAX_ROLES = 15
ROLES_PER_COMPANY = 2
FRESH_DAYS = 3
PREPARE_WITHIN_DAYS = 2
_PREFERRED_CITY = ("pune", "bengaluru", "bangalore", "remote")
_THREAD_LINK = "https://mail.google.com/mail/u/0/#all/"


def _application_actions(
    key: str, app: dict[str, Any], today: date, interviewed_on: str = ""
) -> list[dict[str, Any]]:
    """`interviewed_on` is the day the owner said the interview took place, if they did: from
    then on nothing is owed to the company, and a follow-up comes due after a few quiet days."""
    last = app["events"][-1]
    # Who a reply should go to: the latest person who wrote, never an automated sender.
    writers = [
        e["from"] for e in app["events"] if e.get("from_person") and e.get("from")
    ]
    base = {
        "thread_id": last["thread_id"],
        "to": writers[-1] if writers else "",
        "company": app["company"],
        "stage": app["stage"],
        "what": "; ".join(app["roles"][:2]),
        "contact": "; ".join(c for c in app["contacts"][:2]),
        "quiet_days": app.get("quiet_days", 0),
        "link": ""
        if last["thread_id"].startswith("manual:")
        else _THREAD_LINK + last["thread_id"],
    }
    actions = []
    soon = (today + timedelta(days=PREPARE_WITHIN_DAYS)).isoformat()
    when = app.get("next_event_date", "")
    if when and when[:10] <= soon:
        actions.append(
            {
                **base,
                "key": f"prepare:{key}:{when[:10]}",
                "type": PREPARE,
                "why": f"Interview or test on {when[:10]}",
            }
        )
    if interviewed_on:
        if follow_up_due(interviewed_on, today):
            quiet = (today - date.fromisoformat(interviewed_on[:10])).days
            actions.append(
                {
                    **base,
                    "key": f"followup:{key}:{interviewed_on[:10]}",
                    "type": FOLLOW_UP,
                    "quiet_days": quiet,
                    "why": f"Interviewed on {interviewed_on[:10]}, no word for {quiet} days",
                }
            )
    elif app["reply_needed"]:
        if last.get("kind") == "interview":
            kind = INVITE  # an invitation to confirm, not a conversation to answer
        else:
            # An automated sender has nobody to reply to: it is a test or a form to finish.
            kind = REPLY if last.get("from_person", True) else TASK
        actions.append(
            {
                **base,
                "key": f"reply:{key}:{app['last_inbound_at'][:10]}",
                "type": kind,
                "why": app["next_step"] or f"They wrote {app['quiet_days']} days ago",
            }
        )
    elif app["follow_up_due"]:
        since = max(app["last_inbound_at"], app["last_outbound_at"])[:10]
        actions.append(
            {
                **base,
                "key": f"followup:{key}:{since}",
                "type": FOLLOW_UP,
                "why": f"Quiet for {app['quiet_days']} days at stage: {app['stage']}",
            }
        )
    return actions


def _role_rank(role: dict[str, Any]):
    place = role.get("location", "").lower()
    return (
        role.get("tier", "Z"),
        0 if any(city in place for city in _PREFERRED_CITY) else 1,
        [-ord(char) for char in role.get("posted", "")],  # newest first
        0 if role.get("connection") else 1,
        role.get("company", ""),
    )


def _role_actions(roles: dict[str, dict[str, Any]], today: date, done: set[str]):
    since = (today - timedelta(days=FRESH_DAYS)).isoformat()
    fresh = [
        (role_id, role)
        for role_id, role in roles.items()
        if role.get("last_seen") == today.isoformat()
        and (role.get("posted") or role.get("first_seen", "")) >= since
        and f"role:{role_id}" not in done
    ]
    picked, per_company = [], {}
    for role_id, role in sorted(fresh, key=lambda item: _role_rank(item[1])):
        company = role["company"]
        if per_company.get(company, 0) >= ROLES_PER_COMPANY:
            continue
        per_company[company] = per_company.get(company, 0) + 1
        connection = role.get("connection", "")
        picked.append(
            {
                "key": f"role:{role_id}",
                "type": ASK_REFERRAL if connection else FIND_REFERRER,
                "company": company,
                "what": role["title"],
                "why": f"Tier {role.get('tier', '?')}, {role.get('location', '')}, "
                f"posted {role.get('posted') or 'recently'}",
                "contact": connection,
                "link": role.get("url", ""),
                "first_seen_at": role.get("first_seen_at", ""),
            }
        )
        if len(picked) >= MAX_ROLES:
            break
    return picked


def build_actions(
    applications: dict[str, dict[str, Any]],
    roles: dict[str, dict[str, Any]],
    today: date,
    done: set[str] = frozenset(),
    closed: dict[str, dict[str, Any]] | None = None,
    interviewed: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Today's open actions, most urgent first, leaving out the ones already marked done and
    anything about an application the owner closed (until that company writes again)."""
    closed, interviewed = closed or {}, interviewed or {}
    actions = []
    for key, app in applications.items():
        latest = app.get("last_inbound_at", "")
        if in_force(closed.get(key), latest):
            continue
        mark = interviewed.get(key)
        on = mark.get("on", "") if in_force(mark, latest) else ""
        actions += [
            action
            for action in _application_actions(key, app, today, on)
            if action["key"] not in done
        ]
    actions += _role_actions(roles, today, set(done))
    position = {name: index for index, name in enumerate(ORDER)}
    stage_rank = {
        "offer": 0,
        "interview": 1,
        "assessment": 2,
        "application_received": 3,
    }

    def urgency(item):
        index, action = item
        # Within follow-ups, the furthest-along process first, then the longest silence.
        if action["type"] == FOLLOW_UP:
            within = (
                stage_rank.get(action.get("stage"), 4),
                -action.get("quiet_days", 0),
            )
        else:
            within = (0, 0)
        return (position[action["type"]], *within, index)

    ranked = sorted(enumerate(actions), key=urgency)
    return [{**action, "priority": n} for n, (_, action) in enumerate(ranked, start=1)]
