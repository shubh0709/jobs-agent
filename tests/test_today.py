from datetime import date

from agent.today import build_actions

TODAY = date(2026, 11, 15)


def app(company="Acme", **changes):
    record = {
        "company": company,
        "roles": ["Backend Engineer"],
        "stage": "interview",
        "reply_needed": False,
        "follow_up_due": False,
        "quiet_days": 4,
        "last_inbound_at": "2026-11-11T09:00:00+00:00",
        "last_outbound_at": "",
        "next_step": "",
        "next_event_date": "",
        "contacts": ["asha@acme.com"],
        "events": [{"thread_id": "t1"}],
    }
    return {**record, **changes}


def role(company, tier="A", posted="2026-11-14", location="Pune, India", connection=""):
    return {
        "company": company,
        "tier": tier,
        "title": "Software Engineer",
        "location": location,
        "url": f"https://{company}.example/job",
        "posted": posted,
        "first_seen": "2026-11-15",
        "last_seen": "2026-11-15",
        "connection": connection,
    }


def kinds(actions):
    return [(a["type"], a["company"]) for a in actions]


def test_actions_are_ordered_reply_prepare_follow_up_then_roles():
    apps = {
        "f": app("Follow", follow_up_due=True),
        "r": app("Reply", reply_needed=True, next_step="Confirm the slot"),
        "p": app("Prep", next_event_date="2026-11-16"),
        "quiet": app("Nothing"),
    }
    roles = {"x": role("Known", connection="Ravi"), "y": role("Unknown")}
    actions = build_actions(apps, roles, TODAY)
    assert kinds(actions) == [
        ("Reply", "Reply"),
        ("Prepare", "Prep"),
        ("Follow up", "Follow"),
        ("Ask referral", "Known"),
        ("Find referrer", "Unknown"),
    ]
    assert [a["priority"] for a in actions] == [1, 2, 3, 4, 5]
    assert actions[0]["why"] == "Confirm the slot"
    assert actions[0]["link"].endswith("#all/t1")






















