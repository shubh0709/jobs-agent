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










def test_marking_done_hides_the_action_and_is_what_the_daily_job_reads(store):
    reply = call(store, "POST", "/api/done", '{"key": "role:r1"}', cookie=signed_in())
    assert reply["statusCode"] == 200
    assert store.get("action_done", "role:r1") is not None
    data = json.loads(call(store, "GET", "/api/today", cookie=signed_in())["body"])
    assert [a["key"] for a in data["actions"]] == ["reply:acme:2026-11-14"]
    assert (
        call(store, "POST", "/api/done", "{}", cookie=signed_in())["statusCode"] == 400
    )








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










class DraftingLambda:
    def __init__(self, payload, error=None):
        self.payload, self.error, self.calls = payload, error, []

    def invoke(self, **kwargs):
        import io

        self.calls.append(kwargs)
        answer = {"Payload": io.BytesIO(json.dumps(self.payload).encode())}
        return {**answer, "FunctionError": self.error} if self.error else answer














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
    store.put("resume_version", "r1:v1", {"role_id": "r1", "filename": "resume.pdf", "file_base64": "abc"})
    store.put("application_attempt", "r1", {"resume_version_id": "r1:v1"})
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














def send(store, path, body):
    return call(store, "POST", path, json.dumps(body), cookie=signed_in())












