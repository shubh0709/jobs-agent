from datetime import UTC, datetime

import boto3
import pytest
from langchain_core.runnables import RunnableLambda
from moto import mock_aws

from agent.extract import MailFacts
from agent.pipeline import run_tracker
from agent.schemas import Email
from agent.store import Store, create_table

NOW = datetime(2026, 11, 14, 12, 0, tzinfo=UTC)


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        resource = boto3.resource("dynamodb", region_name="ap-south-1")
        yield Store(create_table(resource, "jobs-test"))


def mail(n, sender, subject, day=10, labels=(), unsub=False, thread=None):
    return Email(
        id=f"m{n}",
        thread_id=thread or f"t{n}",
        sender=sender,
        subject=subject,
        body_preview="Regards, Asha 9876543210",
        list_unsubscribe=unsub,
        label_ids=list(labels),
        received_at=datetime(2026, 11, day, 9, 0, tzinfo=UTC),
    )


INBOX = [
    mail(1, "Asha Rao <asha@acme.com>", "Interview for Backend Engineer", thread="t1"),
    mail(2, "me@gmail.com", "Re: Interview", day=11, labels=["SENT"], thread="t1"),
    mail(3, "jobalerts-noreply@linkedin.com", "30 new jobs", unsub=True),
    mail(4, "news@substack.com", "Weekly", unsub=True),
    mail(5, "x1=@naukri.com", "✉️ Job | Java Developer in Pune"),
    mail(6, "billing@shop.com", "Your position in the queue"),
]


class FakeGmail:
    def __init__(self, emails):
        self.emails, self.queries = emails, []

    def fetch_query(self, query, max_results=5000):
        self.queries.append(query)
        return list(self.emails)


def model(calls):
    def answer(request):
        calls.append(request["subject"])
        if "Interview" in request["subject"]:
            return MailFacts(
                is_hiring_related=True,
                kind="interview",
                company="Acme",
                role="Backend Engineer",
                contact_name="Asha Rao",
                needs_my_reply=True,
            )
        return MailFacts(is_hiring_related=False)

    return RunnableLambda(answer)


def run(store, emails=INBOX, calls=None, **kwargs):
    calls = [] if calls is None else calls
    options = {"days": 60, "now": NOW, "dry_run": False, **kwargs}
    return run_tracker(FakeGmail(emails), model(calls), store, **options)


def test_only_candidate_mail_is_read_by_the_model(store):
    calls = []
    summary = run(store, calls=calls)
    assert sorted(calls) == [
        "Interview for Backend Engineer",
        "Your position in the queue",
    ]
    assert summary["buckets"] == {
        "candidate": 2,
        "sent": 1,
        "alert": 1,
        "bulk": 1,
        "portal_recruiter": 1,
    }
    assert (summary["read_by_model"], summary["hiring_related"]) == (2, 1)


def test_the_window_is_passed_to_gmail_and_drafts_are_left_out(store):
    gmail = FakeGmail(INBOX)
    run_tracker(gmail, model([]), store, days=60, now=NOW)
    assert gmail.queries == ["newer_than:60d -in:drafts -in:chats"]


def test_applications_and_contacts_are_saved(store):
    run(store)
    application = store.get("application", "acme")
    assert application["stage"] == "interview"
    assert application["waiting_on"] == "them"  # I replied in the same thread
    contact = store.get("contact", "asha@acme.com")
    assert (contact["name"], contact["phones"]) == ("Asha Rao", ["9876543210"])


def test_a_dry_run_reports_the_same_but_saves_nothing(store):
    summary = run(store, dry_run=True)
    assert list(summary["applications"]) == ["acme"]
    assert store.list("application") == []
    assert store.list("contact") == []
    assert store.list("processed") == []


def test_a_second_run_does_not_send_the_same_mail_to_the_model_again(store):
    run(store)
    calls = []
    summary = run(store, calls=calls)
    assert calls == []
    assert summary["read_by_model"] == 0
    assert store.get("application", "acme")["stage"] == "interview"


def test_new_mail_on_a_later_run_updates_the_stored_application(store):
    run(store)
    later = [*INBOX, mail(7, "Asha Rao <asha@acme.com>", "Interview moved", day=13)]
    run(store, emails=later)
    application = store.get("application", "acme")
    assert [e["email_id"] for e in application["events"]] == ["m1", "m7"]
    assert application["waiting_on"] == "me"  # their newer mail asks for a reply


def test_mail_the_model_fails_on_is_skipped_now_and_retried_next_run(store):
    from botocore.exceptions import ClientError

    state = {"broken": True}

    def answer(request):
        if state["broken"] and "Interview" in request["subject"]:
            raise ClientError({"Error": {"Code": "ModelErrorException"}}, "Converse")
        if "Interview" in request["subject"]:
            return MailFacts(is_hiring_related=True, kind="interview", company="Acme")
        return MailFacts(is_hiring_related=False)

    chain = RunnableLambda(answer)
    first = run_tracker(FakeGmail(INBOX), chain, store, days=60, now=NOW, dry_run=False)
    assert first["model_failed"] == 1
    assert store.get("application", "acme") is None
    assert store.get("processed", "m1") is None

    state["broken"] = False
    second = run_tracker(
        FakeGmail(INBOX), chain, store, days=60, now=NOW, dry_run=False
    )
    assert (second["read_by_model"], second["model_failed"]) == (1, 0)
    assert store.get("application", "acme")["stage"] == "interview"


def test_hiring_mail_with_no_company_is_reported_as_unplaced(store):
    def answer(_request):
        return MailFacts(is_hiring_related=True, kind="rejection", company="")

    inbox = [mail(1, "noreply@x.example", "Your application status")]
    summary = run_tracker(
        FakeGmail(inbox), RunnableLambda(answer), store, days=60, now=NOW
    )
    assert summary["applications"] == {}
    assert summary["unplaced"] == [
        {
            "from": "noreply@x.example",
            "subject": "Your application status",
            "kind": "rejection",
        }
    ]
