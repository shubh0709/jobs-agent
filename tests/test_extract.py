from datetime import UTC, datetime

import pytest
from botocore.exceptions import ClientError
from langchain_core.runnables import RunnableLambda

from agent.extract import FAILED, NOT_HIRING, MailFacts, extract_many, find_phones
from agent.redact import redact_light
from agent.schemas import Email


def mail(n, subject="Interview", body="See you"):
    return Email(
        id=str(n),
        thread_id=f"t{n}",
        sender="Asha <asha@acme.com>",
        subject=subject,
        body_preview=body,
        received_at=datetime(2026, 11, 14, 9, 0, tzinfo=UTC),
    )


def test_one_result_per_email_in_order():
    def model(request):
        return MailFacts(is_hiring_related=True, company=request["subject"])

    facts = extract_many(
        [mail(1, "A"), mail(2, "B"), mail(3, "C")], RunnableLambda(model)
    )
    assert [f.company for f in facts] == ["A", "B", "C"]


def test_the_model_sees_the_sender_the_received_date_and_a_trimmed_body():
    seen = {}

    def model(request):
        seen.update(request)
        return NOT_HIRING

    extract_many([mail(1, body="x" * 9000)], RunnableLambda(model))
    assert seen["sender"] == "Asha <asha@acme.com>"
    assert seen["received"] == "2026-11-14"
    assert len(seen["body"]) == 2500


def test_secrets_are_masked_but_phones_and_links_reach_the_model():
    seen = {}

    def model(request):
        seen.update(request)
        return NOT_HIRING

    body = "Call 98765 43210, join https://meet.example.com/abc?x=1. Your OTP is 4821"
    extract_many([mail(1, body=body)], RunnableLambda(model))
    assert "98765 43210" in seen["body"]
    assert "https://meet.example.com/abc?x=1" in seen["body"]
    assert "4821" not in seen["body"]


def test_a_reply_that_is_not_the_schema_is_marked_failed():
    facts = extract_many([mail(1)], RunnableLambda(lambda _request: None))
    assert facts[0] is FAILED


def bad_answer():
    return ClientError(
        {"Error": {"Code": "ModelErrorException", "Message": "invalid sequence"}},
        "Converse",
    )


def test_a_malformed_model_answer_gets_one_more_try():
    attempts = []

    def flaky(request):
        attempts.append(request["subject"])
        if len(attempts) == 1:
            raise bad_answer()
        return MailFacts(is_hiring_related=True, company="Acme")

    facts = extract_many([mail(1)], RunnableLambda(flaky))
    assert facts[0].company == "Acme"
    assert len(attempts) == 2


def test_an_email_the_model_keeps_failing_on_does_not_stop_the_others():
    def model(request):
        if request["subject"] == "bad":
            raise bad_answer()
        return MailFacts(is_hiring_related=True, company=request["subject"])

    facts = extract_many(
        [mail(1, "A"), mail(2, "bad"), mail(3, "C")], RunnableLambda(model)
    )
    assert facts[0].company == "A"
    assert facts[1] is FAILED
    assert facts[2].company == "C"


def test_other_aws_errors_still_stop_the_run():
    def throttled(_request):
        raise ClientError({"Error": {"Code": "ThrottlingException"}}, "Converse")

    with pytest.raises(ClientError):
        extract_many([mail(1)], RunnableLambda(throttled))


def test_no_emails_means_no_model_call():
    class Exploding:
        def batch(self, *_a, **_k):
            raise AssertionError("must not be called")

    assert extract_many([], Exploding()) == []


def test_light_redaction_keeps_phones_links_and_long_numbers():
    text = "Ref 123456789, call +91 9876543210, see https://x.example.com/a/b?c=1"
    assert redact_light(text) == text


def test_light_redaction_still_masks_secrets_cards_and_pan():
    assert redact_light("OTP is 4821") == "OTP is [REDACTED]"
    assert redact_light("Card 4111 1111 1111 1111") == "Card [NUMBER]"
    assert redact_light("PAN ABCDE1234F") == "PAN [PAN]"


def test_phones_are_found_in_common_signature_formats():
    text = "M: +91 98765 43210 | Desk 020-41234567 | Alt: 9123456780, 091234-56781"
    assert find_phones(text) == ["9876543210", "9123456780", "9123456781"]


def test_the_same_phone_written_twice_is_listed_once():
    assert find_phones("+91-9876543210 / 98765-43210") == ["9876543210"]


def test_long_ids_and_numbers_in_links_are_not_phones():
    text = (
        "Job number 2107804589123, https://x.example.com/job/9876543210 id=9876543210"
    )
    assert find_phones(text) == []


def test_placeholder_words_from_the_model_become_empty():
    facts = MailFacts(
        is_hiring_related=True, company=" N/A ", role="None", next_step="-"
    )
    assert (facts.company, facts.role, facts.next_step) == ("", "", "")


def test_the_senders_team_is_not_a_role_or_a_person():
    facts = MailFacts(
        is_hiring_related=True,
        role="Talent Acquisition Team",
        contact_name="Hiring Team",
    )
    assert (facts.role, facts.contact_name) == ("", "")
    kept = MailFacts(is_hiring_related=True, role="HR Analytics Engineer")
    assert kept.role == "HR Analytics Engineer"
