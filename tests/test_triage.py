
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






def test_a_recruiters_job_mail_through_naukri_is_a_portal_recruiter_mail():
    email = mail("asha.raoabc123=@naukri.com", "✉️ Job | Java Developer in Pune")
    assert bucket_of(email) == Bucket.PORTAL_RECRUITER
















