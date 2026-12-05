import json
from datetime import UTC, datetime
from types import SimpleNamespace

import boto3
import pytest
from langchain_core.runnables import RunnableLambda
from moto import mock_aws

import lambda_function
from agent.extract import MailFacts
from agent.job import run_daily
from agent.profile import Profile
from agent.runtime import profile_from
from agent.sheets_client import SheetsClient
from agent.store import Store, create_table
from tests.test_careers import TAB, gh_job, web
from tests.test_pipeline import INBOX, FakeGmail
from tests.test_sheets import FakeSheets

NOW = datetime(2026, 11, 14, 20, 0, tzinfo=UTC)  # 01:30 on the 15th in India


@pytest.fixture
def aws(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        yield


def answer(request):
    if "Interview" in request["subject"]:
        return MailFacts(
            is_hiring_related=True,
            kind="interview",
            company="Acme",
            needs_my_reply=True,
        )
    return MailFacts(is_hiring_related=False)


def test_the_daily_run_updates_every_tab_and_reports_counts(aws):
    store = Store(
        create_table(boto3.resource("dynamodb", region_name="ap-south-1"), "t")
    )
    fake = FakeSheets({"Companies": TAB})
    posted = "2026-11-14"
    summary = run_daily(
        gmail=FakeGmail(INBOX),
        extractor=RunnableLambda(answer),
        http=web([gh_job(1, posted=posted), gh_job(2, posted=posted)]),
        store=store,
        sheets=SheetsClient(fake, "sheet-id"),
        now=NOW,
        profile=Profile(name="Dev Kumar"),
        templates={"connection_note": "Hi from {me} about {role} at {company}"},
    )
    assert summary["date"] == "2026-11-15"  # the owner's date, not UTC's
    assert (
        summary["applications"],
        summary["companies_read"],
        summary["new_roles"],
    ) == (1, 1, 2)
    assert {"Pipeline", "Recruiters", "Today", "Queue", "Calls"} <= set(fake.tabs)
    today_rows = fake.tabs["Today"][1:]
    # The owner replied on the 11th and has heard nothing since: a follow-up, then the roles.
    assert [row[1] for row in today_rows] == [
        "Follow up",
        "Ask referral",
        "Ask referral",
    ]
    assert summary["actions"] == len(today_rows)
    assert fake.tabs["Companies"] == TAB  # the owner's own tab is only read
    # The Naukri recruiter mail in the test inbox became a lead in the queue, and is stored.
    assert summary["new_leads"] == 1
    assert [row[1] for row in fake.tabs["Queue"][1:]] == ["Naukri invite"]
    assert store.get("today", "latest")["queue"][0]["title"] == "Java Developer"


def test_the_profile_comes_from_the_setting_or_the_local_file(tmp_path):
    assert profile_from({}, tmp_path) is None
    (tmp_path / "profile.toml").write_text('name = "From File"\n')
    assert profile_from({}, tmp_path).name == "From File"
    assert (
        profile_from({"PROFILE_TOML": 'name = "From Setting"'}, tmp_path).name
        == "From Setting"
    )


def setup_parameters():
    ssm = boto3.client("ssm")
    for name, value in [
        ("google-token-json", "{}"),
        ("profile-toml", 'name = "X"'),
        ("run-token", "s3cret"),
    ]:
        ssm.put_parameter(Name=f"/jobs-agent/{name}", Value=value, Type="SecureString")


def web_event(token=None):
    query = {"token": token} if token is not None else None
    return {
        "requestContext": {"http": {"method": "GET"}},
        "queryStringParameters": query,
    }


class FakeLambda:
    def __init__(self):
        self.calls = []

    def invoke(self, **kwargs):
        self.calls.append(kwargs)


CONTEXT = SimpleNamespace(
    invoked_function_arn="arn:aws:lambda:ap-south-1:1:function:jobs-agent-daily"
)


def test_a_scheduled_event_loads_the_secrets_and_runs_the_job(aws):
    setup_parameters()
    env, seen = {"PARAM_PREFIX": "/jobs-agent"}, {}

    def run(settings):
        seen.update(settings)
        return {"actions": 3}

    assert lambda_function.handler(
        {"source": "schedule"}, CONTEXT, env=env, run=run
    ) == {"actions": 3}
    assert seen["GOOGLE_TOKEN_JSON"] == "{}" and seen["PROFILE_TOML"] == 'name = "X"'


def test_the_link_starts_a_background_run_only_with_the_right_token(aws):
    setup_parameters()
    client, ran = FakeLambda(), []
    call = lambda event: lambda_function.handler(
        event,
        CONTEXT,
        env={"PARAM_PREFIX": "/jobs-agent"},
        lambda_client=client,
        run=ran.append,
    )
    assert call(web_event("s3cret"))["statusCode"] == 202
    assert client.calls[0]["InvocationType"] == "Event"
    assert json.loads(client.calls[0]["Payload"]) == {"source": "link"}
    for bad in (web_event("wrong"), web_event(""), web_event()):
        assert call(bad)["statusCode"] == 403
    assert (
        len(client.calls) == 1 and ran == []
    )  # the web request itself never runs the job


def test_a_run_that_fails_raises_so_the_alarm_fires(aws):
    setup_parameters()

    def boom(_settings):
        raise RuntimeError("Gmail sign-in expired")

    with pytest.raises(RuntimeError, match="sign-in expired"):
        lambda_function.handler(
            {}, CONTEXT, env={"PARAM_PREFIX": "/jobs-agent"}, run=boom
        )


class FakeDraftGmail:
    def __init__(self):
        self.made = []

    def create_reply_draft(self, thread_id, to, text):
        self.made.append((thread_id, to, text))
        return "draft-1"


def test_a_draft_is_created_only_for_an_action_with_a_draft_and_a_person(aws):
    from agent.runtime import create_draft

    store = Store(
        create_table(boto3.resource("dynamodb", region_name="ap-south-1"), "t")
    )
    actions = [
        {
            "key": "followup:a",
            "draft": "Hi Asha",
            "to": "asha@acme.com",
            "thread_id": "t1",
        },
        {"key": "task:b", "draft": "", "to": "", "thread_id": "t2"},
    ]
    store.put("today", "latest", {"date": "2026-11-15", "actions": actions})
    gmail = FakeDraftGmail()
    assert create_draft({}, "followup:a", store, gmail) == {
        "ok": True,
        "draft_id": "draft-1",
        "to": "asha@acme.com",
    }
    assert gmail.made == [("t1", "asha@acme.com", "Hi Asha")]
    assert create_draft({}, "task:b", store, gmail)["ok"] is False
    assert create_draft({}, "gone", store, gmail)["ok"] is False
    assert len(gmail.made) == 1


def test_a_draft_task_is_routed_to_the_draft_maker_not_the_daily_run(aws):
    setup_parameters()
    ran, asked = [], []

    def draft(_env, key):
        asked.append(key)
        return {"ok": True}

    event = {"task": "draft", "key": "followup:a"}
    reply = lambda_function.handler(
        event, CONTEXT, env={"PARAM_PREFIX": "/jobs-agent"}, run=ran.append, draft=draft
    )
    assert reply == {"ok": True} and asked == ["followup:a"] and ran == []


def test_a_roles_only_run_reads_feeds_marks_new_roles_and_never_touches_mail(aws):
    from agent.job import run_roles

    store = Store(
        create_table(boto3.resource("dynamodb", region_name="ap-south-1"), "t")
    )
    fake = FakeSheets({"Companies": TAB})
    sheets = SheetsClient(fake, "sheet-id")
    morning = datetime(2026, 11, 15, 1, 30, tzinfo=UTC)
    afternoon = datetime(2026, 11, 15, 9, 30, tzinfo=UTC)
    run_daily(
        gmail=FakeGmail(INBOX),
        extractor=RunnableLambda(answer),
        http=web([gh_job(1, posted="2026-11-14")]),
        store=store,
        sheets=sheets,
        now=morning,
    )
    status = store.get("status", "latest")
    assert (
        status["mail_checked_at"] == status["roles_checked_at"] == morning.isoformat()
    )

    summary = run_roles(
        http=web([gh_job(1, posted="2026-11-14"), gh_job(2, posted="2026-11-15")]),
        store=store,
        sheets=sheets,
        now=afternoon,
    )
    assert summary["new_roles"] == 1 and "mail_fetched" not in summary
    status = store.get("status", "latest")
    assert (
        status["mail_checked_at"] == morning.isoformat()
    )  # mail was not checked again
    assert (status["roles_checked_at"], status["previous_roles_checked_at"]) == (
        afternoon.isoformat(),
        morning.isoformat(),
    )
    # Only the role that appeared in the afternoon is newer than the previous check.
    seen = {r["id"]: r["first_seen_at"] for r in store.list("role")}
    newer = [
        role_id
        for role_id, at in seen.items()
        if at > status["previous_roles_checked_at"]
    ]
    assert newer == ["greenhouse:acme:2"]
    actions = store.get("today", "latest")["actions"]
    assert any(a.get("first_seen_at") == afternoon.isoformat() for a in actions)


def test_a_roles_task_is_routed_to_the_roles_only_run(aws):
    setup_parameters()
    ran = []
    reply = lambda_function.handler(
        {"task": "roles"},
        CONTEXT,
        env={"PARAM_PREFIX": "/jobs-agent"},
        run=ran.append,
        roles=lambda _env: {"new_roles": 2},
    )
    assert reply == {"new_roles": 2} and ran == []


def test_a_role_marked_applied_becomes_a_tracked_application_at_the_next_run(aws):
    store = Store(
        create_table(boto3.resource("dynamodb", region_name="ap-south-1"), "t")
    )
    fake = FakeSheets({"Companies": TAB})
    applied = {
        "company": "Beta Corp",
        "company_key": "beta",
        "title": "Backend Engineer",
        "url": "u",
        "via": "referral",
        "on": "2026-11-10",
        "at": "2026-11-10T08:00:00+00:00",
    }
    store.put("applied", "r1", applied)
    run_daily(
        gmail=FakeGmail(INBOX),
        extractor=RunnableLambda(answer),
        http=web([gh_job(1)]),
        store=store,
        sheets=SheetsClient(fake, "sheet-id"),
        now=NOW,
    )
    beta = store.get("application", "beta")
    assert beta["stage"] == "application_received" and beta["roles"] == [
        "Backend Engineer"
    ]
    assert (
        beta["waiting_on"] == "them" and beta["follow_up_due"] is True
    )  # quiet since the 10th
    assert beta["events"][0]["thread_id"] == "manual:r1"
    assert (
        store.get("application", "acme")["stage"] == "interview"
    )  # mail-based ones are untouched
    assert "Beta Corp" in [row[1] for row in fake.tabs["Pipeline"][1:]]
    follow_up = next(
        a
        for a in store.get("today", "latest")["actions"]
        if a["company"] == "Beta Corp"
    )
    assert follow_up["type"] == "Follow up" and follow_up["link"] == ""

    run_daily(
        gmail=FakeGmail(INBOX),
        extractor=RunnableLambda(answer),
        http=web([gh_job(1)]),
        store=store,
        sheets=SheetsClient(fake, "sheet-id"),
        now=NOW,
    )
    assert (
        len(store.get("application", "beta")["events"]) == 1
    )  # folding twice adds nothing


def test_a_lead_for_a_job_the_roles_list_already_has_is_not_queued(aws):
    from datetime import date

    from agent.job import refresh_today

    store = Store(
        create_table(boto3.resource("dynamodb", region_name="ap-south-1"), "t")
    )
    sheets = SheetsClient(FakeSheets({"Companies": TAB}), "sheet-id")
    lead = {
        "source": "Instahyre",
        "location": "Pune",
        "experience": "",
        "salary": "",
        "link": "x",
        "received": "2026-11-15",
    }
    store.put(
        "lead",
        "a",
        {
            **lead,
            "company": "Acme Technologies",
            "title": "Senior Software Engineer - Java",
        },
    )
    store.put("lead", "b", {**lead, "company": "Acme", "title": "Backend Engineer"})
    store.put(
        "role",
        "greenhouse:acme:1",
        {
            "company": "Acme",
            "title": "Senior Software Engineer, Java",
            "tier": "B",
            "last_seen": "2026-11-15",
        },
    )
    refresh_today(store, sheets, date(2026, 11, 15), None, {})
    assert [q["id"] for q in store.get("today", "latest")["queue"]] == ["b"]
