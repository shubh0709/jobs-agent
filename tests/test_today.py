from datetime import date

from agent.sheet_view import TODAY_HEADER, done_keys, sync_today
from agent.sheets_client import SheetsClient
from agent.today import build_actions
from tests.test_sheets import FakeSheets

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


def test_an_interview_more_than_two_days_away_is_not_a_prepare_action_yet():
    assert build_actions({"a": app(next_event_date="2026-11-18")}, {}, TODAY) == []
    assert kinds(
        build_actions({"a": app(next_event_date="2026-11-17")}, {}, TODAY)
    ) == [("Prepare", "Acme")]


def test_roles_are_fresh_still_open_capped_per_company_and_ranked():
    roles = {
        "a1": role("Acme", posted="2026-11-15"),
        "a2": role("Acme", posted="2026-11-14"),
        "a3": role("Acme", posted="2026-11-13"),
        "old": role("Old", posted="2026-11-01"),
        "b": role("TierB", tier="B", posted="2026-11-15"),
        "hyd": role("Hyd", location="Hyderabad, India", posted="2026-11-15"),
        "closed": {**role("Closed"), "last_seen": "2026-11-10"},
    }
    actions = build_actions({}, roles, TODAY)
    assert [a["key"] for a in actions] == ["role:a1", "role:a2", "role:hyd", "role:b"]


def test_at_most_fifteen_roles_are_listed():
    roles = {f"r{n}": role(f"Co{n}") for n in range(40)}
    assert len(build_actions({}, roles, TODAY)) == 15


def test_done_actions_do_not_come_back_but_a_newer_mail_makes_a_new_one():
    apps = {"a": app(reply_needed=True)}
    [first] = build_actions(apps, {"x": role("Acme")}, TODAY, done={"role:x"})
    assert first["key"] == "reply:a:2026-11-11"
    assert build_actions(apps, {}, TODAY, done={first["key"]}) == []
    newer = {"a": app(reply_needed=True, last_inbound_at="2026-11-14T09:00:00+00:00")}
    assert [a["key"] for a in build_actions(newer, {}, TODAY, done={first["key"]})] == [
        "reply:a:2026-11-14"
    ]


def test_the_today_tab_is_written_and_done_marks_are_read_back():
    fake = FakeSheets()
    client = SheetsClient(fake, "sheet-id")
    actions = build_actions({"a": app(reply_needed=True)}, {"x": role("Beta")}, TODAY)
    assert sync_today(client, actions) == 2
    assert fake.tabs["Today"][0] == TODAY_HEADER
    assert done_keys(client) == set()
    fake.tabs["Today"][2][TODAY_HEADER.index("Done")] = "x"
    assert done_keys(client) == {"role:x"}


def test_a_pending_item_from_an_automated_sender_is_a_task_not_a_reply():
    robot = app(
        "PwC", reply_needed=True, events=[{"thread_id": "t9", "from_person": False}]
    )
    person = app(
        "Acme", reply_needed=True, events=[{"thread_id": "t1", "from_person": True}]
    )
    actions = build_actions({"p": robot, "a": person}, {}, TODAY)
    assert kinds(actions) == [("Reply", "Acme"), ("Complete task", "PwC")]


def test_an_application_action_says_which_person_and_thread_a_reply_goes_to():
    events = [
        {"thread_id": "t1", "from": "asha@acme.com", "from_person": True},
        {"thread_id": "t2", "from": "noreply@acme.com", "from_person": False},
    ]
    [action] = build_actions({"a": app(follow_up_due=True, events=events)}, {}, TODAY)
    assert (action["to"], action["thread_id"]) == ("asha@acme.com", "t2")
    robots = [{"thread_id": "t9", "from": "noreply@acme.com", "from_person": False}]
    [action] = build_actions({"a": app(follow_up_due=True, events=robots)}, {}, TODAY)
    assert action["to"] == ""


def test_follow_ups_are_ordered_by_how_far_along_then_by_how_long_quiet():
    apps = {
        "applied": app(
            "Applied", stage="application_received", follow_up_due=True, quiet_days=9
        ),
        "interview_short": app(
            "InterviewShort", stage="interview", follow_up_due=True, quiet_days=3
        ),
        "interview_long": app(
            "InterviewLong", stage="interview", follow_up_due=True, quiet_days=8
        ),
        "test": app("Test", stage="assessment", follow_up_due=True, quiet_days=12),
    }
    assert [a["company"] for a in build_actions(apps, {}, TODAY)] == [
        "InterviewLong",
        "InterviewShort",
        "Test",
        "Applied",
    ]


def test_a_closed_application_asks_for_nothing_until_the_company_writes_again():
    apps = {"acme": app(reply_needed=True)}
    mark = {
        "on": "2026-11-12",
        "reason": "not interested",
        "last_mail_at": "2026-11-11T09:00:00+00:00",
    }
    assert build_actions(apps, {}, TODAY, closed={"acme": mark}) == []
    apps["acme"]["last_inbound_at"] = "2026-11-14T08:00:00+00:00"
    assert kinds(build_actions(apps, {}, TODAY, closed={"acme": mark})) == [
        ("Reply", "Acme")
    ]


def test_after_an_interview_marked_done_a_follow_up_comes_due_in_three_days():
    apps = {"acme": app(reply_needed=True)}
    mark = {"on": "2026-11-13", "last_mail_at": "2026-11-11T09:00:00+00:00"}
    assert (
        build_actions(apps, {}, TODAY, interviewed={"acme": mark}) == []
    )  # two days: wait
    [action] = build_actions(apps, {}, date(2026, 11, 16), interviewed={"acme": mark})
    assert (action["type"], action["key"]) == ("Follow up", "followup:acme:2026-11-13")
    assert "Interviewed on 2026-11-13" in action["why"]
    assert build_actions(apps, {}, date(2026, 12, 10), interviewed={"acme": mark}) == []


def test_an_interview_invitation_is_not_shown_as_a_plain_reply():
    invite = app(reply_needed=True, events=[{"thread_id": "t1", "kind": "interview"}])
    chat = app(
        "Beta", reply_needed=True, events=[{"thread_id": "t2", "kind": "outreach"}]
    )
    actions = build_actions({"acme": invite, "beta": chat}, {}, TODAY)
    assert kinds(actions) == [("Interview invite", "Acme"), ("Reply", "Beta")]
