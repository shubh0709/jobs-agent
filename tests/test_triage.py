import pytest

from agent.schemas import Email
from agent.triage import Bucket, bucket_of


def mail(sender, subject="Hello", body="", unsub=False, labels=()):
    return Email(
        id="1",
        thread_id="t",
        sender=sender,
        subject=subject,
        body_preview=body,
        list_unsubscribe=unsub,
        label_ids=list(labels),
    )


def test_mail_the_owner_sent_is_its_own_bucket():
    assert bucket_of(mail("me@gmail.com", "Re: Interview", labels=["SENT"])) == (
        Bucket.SENT
    )


@pytest.mark.parametrize(
    "sender",
    [
        "LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>",
        "noreply@instahyre.com",
        "voila@alerts.cutshort.io",
        "donotreply_mailer@naukri.com",
        "info@minis.naukri.com",
        "noreply@ambitionbox.com",
    ],
)
def test_portal_digests_are_alerts(sender):
    assert bucket_of(mail(sender, "New jobs for you", unsub=True)) == Bucket.ALERT


def test_a_recruiters_job_mail_through_naukri_is_a_portal_recruiter_mail():
    email = mail("asha.raoabc123=@naukri.com", "✉️ Job | Java Developer in Pune")
    assert bucket_of(email) == Bucket.PORTAL_RECRUITER


def test_a_linkedin_recruiter_message_is_a_candidate_not_an_alert():
    email = mail(
        "Asha via LinkedIn <inmail-hit-reply@linkedin.com>",
        "Opportunity at Acme",
        body="I am hiring for a backend role",
    )
    assert bucket_of(email) == Bucket.CANDIDATE


@pytest.mark.parametrize(
    "sender",
    [
        "citi@myworkday.com",
        "eino.fa.sender@workflow.mail.us2.cloud.oraclecloud.com",
        "no-reply@doselect.email",
        "admin@hirepro.in",
        "no-reply@hire.lever.co",
    ],
)
def test_hiring_system_mail_is_a_candidate_even_with_an_unsubscribe_header(sender):
    assert bucket_of(mail(sender, "An update", unsub=True)) == Bucket.CANDIDATE


def test_a_newsletter_is_bulk_even_when_it_mentions_hiring():
    email = mail(
        "news@substack.com", "This week", body="Who is hiring engineers", unsub=True
    )
    assert bucket_of(email) == Bucket.BULK


def test_a_strong_subject_rescues_mail_with_an_unsubscribe_header():
    email = mail(
        "careers@acme.com", "Interview confirmation - Software Engineer", unsub=True
    )
    assert bucket_of(email) == Bucket.CANDIDATE


def test_a_personal_mail_with_job_words_is_a_candidate():
    email = mail(
        "sakshi@acquirex.io", "Job Description - AI Engineer", body="Please find the JD"
    )
    assert bucket_of(email) == Bucket.CANDIDATE


def test_job_words_in_the_body_alone_are_enough():
    email = mail(
        "priya@acme.com", "Quick question", body="Could you share your notice period?"
    )
    assert bucket_of(email) == Bucket.CANDIDATE


def test_a_personal_mail_without_job_words_is_bulk():
    email = mail("ebill@airtel.com", "Bill for your Wi-Fi", body="Amount due Rs 999")
    assert bucket_of(email) == Bucket.BULK


def test_a_lookalike_domain_is_not_treated_as_the_portal():
    email = mail("x@notnaukri.com", "Interview tomorrow", body="See you at 3 pm")
    assert bucket_of(email) == Bucket.CANDIDATE
