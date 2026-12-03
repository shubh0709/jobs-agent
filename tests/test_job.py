from datetime import UTC, datetime
from types import SimpleNamespace

import boto3
import pytest
from langchain_core.runnables import RunnableLambda
from moto import mock_aws

from agent.extract import MailFacts
from agent.job import run_daily
from agent.profile import Profile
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








class FakeDraftGmail:
    def __init__(self):
        self.made = []

    def create_reply_draft(self, thread_id, to, text):
        self.made.append((thread_id, to, text))
        return "draft-1"












