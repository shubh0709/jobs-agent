from datetime import UTC, datetime

from agent.extract import MailFacts
from agent.schemas import Email
from agent.tracker import (
    merge_applications,
)

NOW = datetime(2026, 11, 14, 12, 0, tzinfo=UTC)


def at(day, hour=9):
    return datetime(2026, 11, day, hour, 0, tzinfo=UTC)


def mail(n, day, sender="Asha Rao <asha@acme.com>", thread="t1", body="", sent=False):
    return Email(
        id=f"m{n}",
        thread_id=thread,
        sender=sender,
        subject=f"Subject {n}",
        body_preview=body,
        label_ids=["SENT"] if sent else [],
        received_at=at(day),
    )


def facts(kind, company="Acme", **more):
    return MailFacts(is_hiring_related=True, kind=kind, company=company, **more)


def apps(pairs, sent=(), existing=None, now=NOW):
    return merge_applications(existing or {}, pairs, list(sent), now)






def test_emails_about_one_company_become_one_application_with_history():
    result = apps(
        [
            (mail(1, 3), facts("outreach", role="Backend Engineer")),
            (mail(2, 6), facts("interview", company="Acme Pvt Ltd")),
        ]
    )
    assert list(result) == ["acme"]
    app = result["acme"]
    assert app["company"] == "Acme"
    assert app["stage"] == "interview"
    assert app["roles"] == ["Backend Engineer"]
    assert [e["kind"] for e in app["events"]] == ["outreach", "interview"]








def test_a_rejection_closes_the_application():
    result = apps([(mail(1, 3), facts("interview")), (mail(2, 5), facts("rejection"))])
    app = result["acme"]
    assert app["stage"] == "rejection"
    assert app["waiting_on"] == "nobody"
    assert app["follow_up_due"] is False
    assert app["reply_needed"] is False


























































def test_one_rejected_role_does_not_close_a_company_with_open_roles():
    pairs = [
        (mail(1, 3, thread="a"), facts("application_received", role="Engineer II")),
        (mail(2, 4, thread="b"), facts("application_received", role="Engineer III")),
        (mail(3, 9, thread="a"), facts("rejection", role="Engineer II")),
    ]
    app = apps(pairs)["acme"]
    assert app["stage"] == "application_received"
    assert app["role_stages"] == {
        "Engineer II": "rejection",
        "Engineer III": "application_received",
    }
    assert app["waiting_on"] == "them"
















def subject_mail(n, day, subject, sender="noreply@acme.example", thread=None):
    email = mail(n, day, sender=sender, thread=thread or f"s{n}")
    email.subject = subject
    return email














