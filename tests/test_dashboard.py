import json
from types import SimpleNamespace

import boto3
import pytest
from moto import mock_aws

import dashboard_function as dash
from agent.store import Store, create_table

ENV = {"PARAM_PREFIX": "/jobs-agent", "DAILY_FUNCTION": "jobs-agent-daily"}
NOW = 1_800_000_000
ACTIONS = [
    {"key": "reply:acme:2026-11-14", "type": "Reply", "company": "Acme", "draft": "Hi"},
    {"key": "role:r1", "type": "Find referrer", "company": "Beta", "draft": ""},
]


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.setattr(dash.time, "sleep", lambda _seconds: None)
    with mock_aws():
        ssm = boto3.client("ssm")
        ssm.put_parameter(
            Name="/jobs-agent/dashboard-login",
            Value="owner:pass123",
            Type="SecureString",
        )
        ssm.put_parameter(
            Name="/jobs-agent/dashboard-secret", Value="sign-key", Type="SecureString"
        )
        table = create_table(boto3.resource("dynamodb", region_name="ap-south-1"), "t")
        store = Store(table)
        store.put("today", "latest", {"date": "2026-11-15", "actions": ACTIONS})
        yield store


class FakeLambda:
    def __init__(self):
        self.calls = []

    def invoke(self, **kwargs):
        self.calls.append(kwargs)


def call(store, method, path, body="", cookie=None, client=None):
    event = {
        "requestContext": {"http": {"method": method}},
        "rawPath": path,
        "body": body,
        "cookies": [f"session={cookie}"] if cookie else [],
    }
    return dash.handler(
        event, SimpleNamespace(), env=ENV, store=store, lambda_client=client, now=NOW
    )


def signed_in():
    return dash.make_session("sign-key", NOW)


def test_without_a_session_the_page_is_a_login_form_and_the_api_refuses(store):
    page = call(store, "GET", "/")
    assert page["statusCode"] == 200 and "Sign in" in page["body"]
    assert "Acme" not in page["body"]
    assert call(store, "GET", "/api/today")["statusCode"] == 401
    assert call(store, "POST", "/api/done", '{"key": "role:r1"}')["statusCode"] == 401
    assert store.list("action_done") == []


def test_the_right_username_and_password_set_a_protected_session_cookie(store):
    reply = call(store, "POST", "/login", "username=owner&password=pass123")
    assert reply["statusCode"] == 303
    [cookie] = reply["cookies"]
    assert all(flag in cookie for flag in ("HttpOnly", "Secure", "SameSite=Strict"))
    value = cookie.split(";")[0].split("=", 1)[1]
    assert call(store, "GET", "/api/today", cookie=value)["statusCode"] == 200


@pytest.mark.parametrize(
    "form", ["username=owner&password=wrong", "username=x&password=pass123", ""]
)
def test_a_wrong_login_is_refused_without_a_cookie(store, form):
    reply = call(store, "POST", "/login", form)
    assert reply["statusCode"] == 403 and "cookies" not in reply


def test_a_forged_or_expired_session_is_refused(store):
    good = signed_in()
    expiry, signature = good.split(".")
    later = f"{int(expiry) + 999999}.{signature}"
    for bad in (later, f"{expiry}.{'0' * 64}", "garbage", ""):
        assert call(store, "GET", "/api/today", cookie=bad or None)["statusCode"] == 401
    expired = dash.make_session("sign-key", NOW - 40 * 86400)
    assert call(store, "GET", "/api/today", cookie=expired)["statusCode"] == 401


def test_a_session_signed_with_another_secret_is_refused(store):
    other = dash.make_session("other-key", NOW)
    assert call(store, "GET", "/api/today", cookie=other)["statusCode"] == 401


def test_signed_in_the_page_and_todays_open_actions_are_served(store):
    page = call(store, "GET", "/", cookie=signed_in())
    assert "Refresh now" in page["body"]
    data = json.loads(call(store, "GET", "/api/today", cookie=signed_in())["body"])
    assert data["date"] == "2026-11-15"
    assert [a["key"] for a in data["actions"]] == ["reply:acme:2026-11-14", "role:r1"]


def test_marking_done_hides_the_action_and_is_what_the_daily_job_reads(store):
    reply = call(store, "POST", "/api/done", '{"key": "role:r1"}', cookie=signed_in())
    assert reply["statusCode"] == 200
    assert store.get("action_done", "role:r1") is not None
    data = json.loads(call(store, "GET", "/api/today", cookie=signed_in())["body"])
    assert [a["key"] for a in data["actions"]] == ["reply:acme:2026-11-14"]
    assert (
        call(store, "POST", "/api/done", "{}", cookie=signed_in())["statusCode"] == 400
    )


def test_refresh_starts_the_daily_function_in_the_background(store):
    client = FakeLambda()
    assert (
        call(store, "POST", "/api/run", "{}", cookie=signed_in(), client=client)[
            "statusCode"
        ]
        == 202
    )
    assert client.calls[0]["FunctionName"] == "jobs-agent-daily"
    assert client.calls[0]["InvocationType"] == "Event"


def test_an_unknown_path_is_not_found(store):
    assert call(store, "GET", "/api/nope", cookie=signed_in())["statusCode"] == 404


def test_the_alert_queue_is_served_and_its_done_marks_hide_leads(store):
    lead = {
        "id": "linkedin:1",
        "title": "Engineer",
        "company": "Acme",
        "source": "LinkedIn alert",
    }
    store.put(
        "today", "latest", {"date": "2026-11-15", "actions": ACTIONS, "queue": [lead]}
    )
    data = json.loads(call(store, "GET", "/api/today", cookie=signed_in())["body"])
    assert [q["id"] for q in data["queue"]] == ["linkedin:1"]
    call(store, "POST", "/api/done", '{"key": "lead:linkedin:1"}', cookie=signed_in())
    data = json.loads(call(store, "GET", "/api/today", cookie=signed_in())["body"])
    assert data["queue"] == []


APPLICATION = {
    "company": "Acme",
    "stage": "interview",
    "waiting_on": "me",
    "reply_needed": True,
    "follow_up_due": False,
    "quiet_days": 2,
    "next_event_date": "2026-11-19",
    "roles": ["Backend Engineer"],
    "role_stages": {},
    "via_agency": ["Curatal"],
    "last_inbound_at": "2026-11-13T09:00:00+00:00",
    "next_step": "Confirm the slot",
    "contacts": ["asha@acme.com"],
    "events": [{"thread_id": "t1"}, {"thread_id": "t2"}],
}


def data(store):
    return json.loads(call(store, "GET", "/api/data", cookie=signed_in())["body"])


def test_the_full_data_has_pipeline_rows_without_the_mail_history(store):
    store.put("application", "acme", APPLICATION)
    store.put(
        "application",
        "old",
        {**APPLICATION, "company": "Old", "stage": "rejection", "reply_needed": False},
    )
    rows = data(store)["pipeline"]
    assert [row["company"] for row in rows] == ["Acme", "Old"]  # rejected ones go last
    assert rows[0]["action"] == "Reply" and rows[0]["mails"] == 2
    assert rows[0]["link"].endswith("#all/t2")
    assert rows[0]["roles"] == [{"title": "Backend Engineer", "stage": ""}]
    assert "events" not in rows[0]


def test_notes_are_saved_and_come_back_on_the_pipeline_and_recruiters(store):
    store.put("application", "acme", APPLICATION)
    store.put(
        "contact",
        "asha@acme.com",
        {"name": "Asha", "phones": [], "companies": ["Acme"]},
    )
    for kind, key, text in [
        ("application", "acme", "spoke to HR"),
        ("contact", "asha@acme.com", "prefers calls"),
    ]:
        body = json.dumps({"kind": kind, "key": key, "text": text})
        assert (
            call(store, "POST", "/api/note", body, cookie=signed_in())["statusCode"]
            == 200
        )
    reply = data(store)
    assert reply["pipeline"][0]["note"] == "spoke to HR"
    assert reply["recruiters"][0]["note"] == "prefers calls"
    bad = call(
        store, "POST", "/api/note", '{"kind": "role", "key": "x"}', cookie=signed_in()
    )
    assert bad["statusCode"] == 400
    assert (
        call(store, "POST", "/api/note", '{"kind": "contact", "key": "x"}')[
            "statusCode"
        ]
        == 401
    )


def test_a_call_marked_for_call_back_becomes_the_first_action_until_done(store):
    body = json.dumps(
        {
            "number": "9876543210",
            "name": "Meera",
            "company": "Gamma",
            "note": "wants CTC",
            "callback": True,
        }
    )
    call(store, "POST", "/api/call", body, cookie=signed_in())
    call(store, "POST", "/api/call", '{"number": "9123456780"}', cookie=signed_in())
    first = data(store)["actions"][0]
    assert (first["type"], first["company"], first["why"]) == (
        "Call back",
        "Gamma",
        "wants CTC",
    )
    assert first["link"] == "tel:+919876543210"
    assert [a["type"] for a in data(store)["actions"]].count("Call back") == 1
    call(
        store,
        "POST",
        "/api/done",
        json.dumps({"key": first["key"]}),
        cookie=signed_in(),
    )
    assert "Call back" not in [a["type"] for a in data(store)["actions"]]


def test_roles_served_are_the_ones_still_open_at_the_latest_read(store):
    role = {
        "company": "Acme",
        "tier": "A",
        "title": "Engineer",
        "location": "Pune",
        "url": "u",
        "posted": "2026-11-14",
        "connection": "",
    }
    store.put("role", "open", {**role, "last_seen": "2026-11-15"})
    store.put("role", "closed", {**role, "last_seen": "2026-11-10"})
    reply = json.loads(call(store, "GET", "/api/roles", cookie=signed_in())["body"])
    assert reply["read_on"] == "2026-11-15"
    assert [r["id"] for r in reply["roles"]] == ["open"]
    assert call(store, "GET", "/api/roles")["statusCode"] == 401


class DraftingLambda:
    def __init__(self, payload, error=None):
        self.payload, self.error, self.calls = payload, error, []

    def invoke(self, **kwargs):
        import io

        self.calls.append(kwargs)
        answer = {"Payload": io.BytesIO(json.dumps(self.payload).encode())}
        return {**answer, "FunctionError": self.error} if self.error else answer


def test_the_draft_button_asks_the_daily_function_and_passes_its_answer_on(store):
    client = DraftingLambda({"ok": True, "draft_id": "d1", "to": "asha@acme.com"})
    reply = call(
        store,
        "POST",
        "/api/draft",
        '{"key": "followup:a"}',
        cookie=signed_in(),
        client=client,
    )
    assert json.loads(reply["body"]) == {
        "ok": True,
        "draft_id": "d1",
        "to": "asha@acme.com",
    }
    assert client.calls[0]["InvocationType"] == "RequestResponse"
    assert json.loads(client.calls[0]["Payload"]) == {
        "task": "draft",
        "key": "followup:a",
    }


def test_a_failed_draft_is_reported_and_needs_a_session(store):
    broken = DraftingLambda({"errorMessage": "boom"}, error="Unhandled")
    reply = call(
        store, "POST", "/api/draft", '{"key": "x"}', cookie=signed_in(), client=broken
    )
    assert reply["statusCode"] == 502 and json.loads(reply["body"])["ok"] is False
    assert (
        call(store, "POST", "/api/draft", '{"key": "x"}', client=broken)["statusCode"]
        == 401
    )
    assert len(broken.calls) == 1


def test_done_items_are_listed_with_what_they_were_and_can_be_undone(store):
    body = json.dumps(
        {
            "key": "role:r1",
            "info": {"type": "Find referrer", "company": "Beta", "what": "Engineer"},
        }
    )
    call(store, "POST", "/api/done", body, cookie=signed_in())
    reply = data(store)
    assert [a["key"] for a in reply["actions"]] == ["reply:acme:2026-11-14"]
    [done] = reply["done_list"]
    assert (done["key"], done["company"], done["type"]) == (
        "role:r1",
        "Beta",
        "Find referrer",
    )

    assert (
        call(store, "POST", "/api/undo", '{"key": "role:r1"}', cookie=signed_in())[
            "statusCode"
        ]
        == 200
    )
    reply = data(store)
    assert (
        "role:r1" in [a["key"] for a in reply["actions"]] and reply["done_list"] == []
    )
    assert call(store, "POST", "/api/undo", '{"key": "role:r1"}')["statusCode"] == 401
    assert (
        call(store, "POST", "/api/undo", "{}", cookie=signed_in())["statusCode"] == 400
    )


def test_done_marks_older_than_a_week_leave_the_done_list_but_stay_done(store):
    store.put("action_done", "role:r1", {"on": "2020-01-01", "company": "Beta"})
    reply = data(store)
    assert reply["done_list"] == []
    assert "role:r1" not in [a["key"] for a in reply["actions"]]


def test_the_status_says_when_each_kind_of_check_last_ran(store):
    times = {
        "mail_checked_at": "2026-11-16T01:30:00+00:00",
        "roles_checked_at": "2026-11-16T09:40:00+00:00",
        "previous_roles_checked_at": "2026-11-16T01:30:00+00:00",
    }
    store.put("status", "latest", times)
    assert (
        json.loads(call(store, "GET", "/api/status", cookie=signed_in())["body"])
        == times
    )
    assert data(store)["status"] == times
    assert call(store, "GET", "/api/status")["statusCode"] == 401


def test_the_two_run_buttons_ask_for_different_runs(store):
    client = FakeLambda()
    call(
        store,
        "POST",
        "/api/run",
        '{"what": "roles"}',
        cookie=signed_in(),
        client=client,
    )
    call(
        store, "POST", "/api/run", '{"what": "all"}', cookie=signed_in(), client=client
    )
    assert [json.loads(c["Payload"]) for c in client.calls] == [
        {"source": "dashboard", "task": "roles"},
        {"source": "dashboard"},
    ]


ROLE = {
    "company": "Beta",
    "company_key": "beta",
    "tier": "A",
    "title": "Backend Engineer",
    "location": "Pune",
    "url": "https://beta.example/job/1",
    "posted": "2026-11-14",
    "connection": "",
    "last_seen": "2026-11-15",
}


def post(store, path, body, **kwargs):
    return call(store, "POST", path, json.dumps(body), cookie=signed_in(), **kwargs)


def test_marking_a_role_applied_adds_it_to_the_pipeline_and_takes_it_off_the_fresh_lists(
    store,
):
    store.put("role", "r1", ROLE)
    assert (
        post(store, "/api/applied", {"id": "r1", "via": "referral"})["statusCode"]
        == 200
    )
    reply = data(store)
    assert "role:r1" not in [a["key"] for a in reply["actions"]]
    [row] = reply["pipeline"]
    assert (row["company"], row["stage"], row["waiting_on"]) == (
        "Beta",
        "application_received",
        "them",
    )
    assert row["roles"] == [
        {"title": "Backend Engineer", "stage": "application_received"}
    ]
    assert row["job_link"] == "https://beta.example/job/1" and row["link"] == ""
    assert "referral" in row["next_step"]
    roles = json.loads(call(store, "GET", "/api/roles", cookie=signed_in())["body"])[
        "roles"
    ]
    assert roles[0]["applied"] is True
    assert [d["type"] for d in reply["done_list"]] == ["Applied"]

    post(store, "/api/unapplied", {"id": "r1"})
    reply = data(store)
    assert reply["pipeline"] == [] and "role:r1" in [a["key"] for a in reply["actions"]]
    assert post(store, "/api/applied", {"id": "gone"})["statusCode"] == 404
    assert call(store, "POST", "/api/applied", '{"id": "r1"}')["statusCode"] == 401


def test_an_applied_role_joins_its_companys_existing_pipeline_row(store):
    store.put(
        "application",
        "beta",
        {**APPLICATION, "company": "Beta", "roles": ["Other Role"]},
    )
    store.put("role", "r1", ROLE)
    post(store, "/api/applied", {"id": "r1"})
    [row] = data(store)["pipeline"]
    assert [r["title"] for r in row["roles"]] == ["Other Role", "Backend Engineer"]


def test_a_pipeline_row_links_to_real_mail_only(store):
    events = [{"thread_id": "t1"}, {"thread_id": "manual:r1"}]
    store.put("application", "acme", {**APPLICATION, "events": events})
    [row] = data(store)["pipeline"]
    assert row["link"].endswith("#all/t1") and row["mails"] == 1


def test_a_snoozed_action_is_hidden_until_its_day_and_can_be_brought_back(store):
    info = {"type": "Reply", "company": "Acme", "what": "Backend"}
    reply = json.loads(
        post(
            store,
            "/api/snooze",
            {"key": "reply:acme:2026-11-14", "days": 3, "info": info},
        )["body"]
    )
    assert reply["ok"] and reply["until"] > "2026-11-15"
    shown = data(store)
    assert "reply:acme:2026-11-14" not in [a["key"] for a in shown["actions"]]
    assert [(s["key"], s["company"]) for s in shown["snoozed"]] == [
        ("reply:acme:2026-11-14", "Acme")
    ]

    post(store, "/api/unsnooze", {"key": "reply:acme:2026-11-14"})
    shown = data(store)
    assert (
        "reply:acme:2026-11-14" in [a["key"] for a in shown["actions"]]
        and shown["snoozed"] == []
    )

    store.put(
        "snooze", "reply:acme:2026-11-14", {"until": "2020-01-01"}
    )  # its day has passed
    assert "reply:acme:2026-11-14" in [a["key"] for a in data(store)["actions"]]
    assert call(store, "POST", "/api/snooze", '{"key": "x"}')["statusCode"] == 401


def test_a_logged_call_can_be_edited_and_deleted(store):
    post(
        store,
        "/api/call",
        {"number": "9876543210", "name": "Mera", "note": "old", "callback": True},
    )
    [logged] = json.loads(call(store, "GET", "/api/calls", cookie=signed_in())["body"])[
        "calls"
    ]
    assert logged["id"]
    change = {
        "id": logged["id"],
        "name": "Meera",
        "company": "Gamma",
        "note": "new note",
        "callback": False,
    }
    assert post(store, "/api/call/update", change)["statusCode"] == 200
    [edited] = json.loads(call(store, "GET", "/api/calls", cookie=signed_in())["body"])[
        "calls"
    ]
    assert (edited["name"], edited["company"], edited["note"], edited["callback"]) == (
        "Meera",
        "Gamma",
        "new note",
        False,
    )
    assert (
        edited["number"] == "9876543210" and edited["at"] == logged["at"]
    )  # these never change
    assert "Call back" not in [a["type"] for a in data(store)["actions"]]

    assert post(store, "/api/call/delete", {"id": logged["id"]})["statusCode"] == 200
    assert (
        json.loads(call(store, "GET", "/api/calls", cookie=signed_in())["body"])[
            "calls"
        ]
        == []
    )
    assert post(store, "/api/call/update", {"id": "nope"})["statusCode"] == 404
    assert call(store, "POST", "/api/call/delete", '{"id": "x"}')["statusCode"] == 401


def test_the_full_data_lists_companies_without_a_readable_feed(store):
    store.put(
        "company",
        "acme",
        {
            "name": "Acme",
            "tier": "B",
            "readable": True,
            "recipe": {"system": "greenhouse", "board": "acme"},
        },
    )
    store.put(
        "company",
        "zed",
        {
            "name": "Zed",
            "tier": "B",
            "readable": False,
            "recipe": {"system": "icims"},
            "careers_url": "https://zed.example/jobs",
        },
    )
    store.put(
        "company",
        "beta",
        {
            "name": "Beta",
            "tier": "A",
            "recipe": {"system": "unknown"},
            "connection": "Asha",
        },
    )
    coverage = data(store)["coverage"]
    assert coverage["total"] == 3
    assert [(c["name"], c["tier"], c["system"]) for c in coverage["missing"]] == [
        ("Beta", "A", "unknown"),
        ("Zed", "B", "icims"),
    ]
    assert coverage["missing"][1]["careers_url"] == "https://zed.example/jobs"


def test_the_dashboard_imports_only_the_modules_it_is_packaged_with():
    import re
    from pathlib import Path

    root = Path(__file__).parent.parent
    copied = re.search(
        r"cp (agent/[^\n]+) build/dashboard/agent/",
        (root / "scripts/deploy.sh").read_text(),
    )
    packaged = {Path(name).stem for name in copied.group(1).split()}
    todo, seen = ["dashboard_function.py"], set()
    while todo:
        source = (root / todo.pop()).read_text()
        for module in re.findall(r"^\s*from agent\.(\w+) import", source, re.MULTILINE):
            if module not in seen:
                seen.add(module)
                todo.append(f"agent/{module}.py")
    assert seen <= packaged, f"not packaged with the dashboard: {seen - packaged}"


def send(store, path, body):
    return call(store, "POST", path, json.dumps(body), cookie=signed_in())


def test_closing_an_application_hides_its_cards_and_reopening_brings_them_back(store):
    store.put("application", "acme", APPLICATION)
    card = {
        "key": "reply:acme:2026-11-13",
        "type": "Reply",
        "company": "Acme",
        "what": "x",
    }
    store.put("today", "latest", {"date": "2026-11-15", "actions": [card], "queue": []})
    assert (
        send(store, "/api/close", {"key": "nobody", "reason": "rejected"})["statusCode"]
        == 404
    )

    send(store, "/api/close", {"key": "acme", "reason": "not interested"})
    reply = data(store)
    assert reply["actions"] == []
    [row] = reply["pipeline"]
    assert row["closed"]["reason"] == "not interested" and row["closed"]["by_me"]
    assert row["action"] == ""

    # A newer mail from the company re-opens it without the owner doing anything.
    store.put(
        "application",
        "acme",
        {**APPLICATION, "last_inbound_at": "2026-11-16T09:00:00+00:00"},
    )
    assert data(store)["pipeline"][0]["closed"] is None

    store.put("application", "acme", APPLICATION)
    send(store, "/api/close", {"key": "acme", "undo": True})
    reply = data(store)
    assert reply["pipeline"][0]["closed"] is None and len(reply["actions"]) == 1


def test_rejected_and_long_quiet_applications_are_closed_without_being_asked(store):
    store.put(
        "application",
        "old",
        {**APPLICATION, "company": "Old", "reply_needed": False, "stale": True},
    )
    store.put(
        "application", "no", {**APPLICATION, "company": "No", "stage": "rejection"}
    )
    states = {row["company"]: row["closed"] for row in data(store)["pipeline"]}
    assert states["Old"] == {
        "reason": "no response in 21 days",
        "on": "",
        "by_me": False,
    }
    assert states["No"]["reason"] == "rejected"


def test_marking_an_interview_done_drops_the_reply_card_and_sets_the_follow_up(store):
    store.put("application", "acme", {**APPLICATION, "next_event_date": ""})
    card = {
        "key": "reply:acme:2026-11-13",
        "type": "Reply",
        "company": "Acme",
        "what": "x",
    }
    store.put("today", "latest", {"date": "2026-11-15", "actions": [card], "queue": []})
    send(store, "/api/interviewed", {"key": "acme"})
    reply = data(store)
    [row] = reply["pipeline"]
    assert reply["actions"] == [] and row["interviewed_by_me"] and row["action"] == ""
    assert row["interviewed"] == "2027-01-15"
    send(store, "/api/interviewed", {"key": "acme", "undo": True})
    assert data(store)["pipeline"][0]["interviewed"] == ""


def test_an_interview_whose_date_has_passed_shows_as_interviewed(store):
    store.put(
        "application",
        "acme",
        {
            **APPLICATION,
            "next_event_date": "",
            "last_event_date": "2026-11-12",
            "reply_needed": False,
        },
    )
    [row] = data(store)["pipeline"]
    assert row["interviewed"] == "2026-11-12" and not row["interviewed_by_me"]


def test_a_dismissed_card_is_listed_apart_from_done_ones_and_can_be_undone(store):
    info = {"type": "Follow up", "company": "Acme", "what": "Backend"}
    post(
        store,
        "/api/done",
        {"key": "followup:acme:2026-11-10", "info": info, "dismissed": True},
    )
    send(store, "/api/done", {"key": "reply:beta:2026-11-10", "info": info})
    how = {d["key"]: d["how"] for d in data(store)["done_list"]}
    assert how == {
        "followup:acme:2026-11-10": "dismissed",
        "reply:beta:2026-11-10": "done",
    }
    send(store, "/api/undo", {"key": "followup:acme:2026-11-10"})
    assert [d["key"] for d in data(store)["done_list"]] == ["reply:beta:2026-11-10"]


def test_an_ask_is_logged_once_per_person_and_its_nudge_reaches_today(store):
    body = {"person": "Asha Rao", "company": "Acme", "role": "SDE", "profile_url": ""}
    first = json.loads(send(store, "/api/ask", body)["body"])
    assert first["ok"]
    again = json.loads(send(store, "/api/ask", {**body, "person": "asha  rao"})["body"])
    assert not again["ok"] and "already asked Asha Rao" in again["error"]
    assert (
        send(store, "/api/ask", {"person": "", "company": "Acme"})["statusCode"] == 400
    )

    [listed] = data(store)["asks"]
    assert (listed["person"], listed["status"]) == ("Asha Rao", "asked")
    assert not [a for a in data(store)["actions"] if a["type"] == "Referral follow-up"]

    # Four days later with no change, a nudge is suggested.
    record = {
        k: v
        for k, v in store.get("ask", first["id"]).items()
        if k not in ("kind", "id")
    }
    store.put("ask", first["id"], {**record, "touched": "2027-01-11"})
    [nudge] = [a for a in data(store)["actions"] if a["type"] == "Referral follow-up"]
    assert nudge["company"] == "Acme" and "Asha" in nudge["draft"]

    send(
        store,
        "/api/ask/update",
        {"id": first["id"], "status": "referred", "note": "form sent"},
    )
    reply = data(store)
    assert (reply["asks"][0]["status"], reply["asks"][0]["note"]) == (
        "referred",
        "form sent",
    )
    assert not [a for a in reply["actions"] if a["type"] == "Referral follow-up"]
    send(store, "/api/ask/delete", {"id": first["id"]})
    assert data(store)["asks"] == []
