from datetime import UTC, datetime

from botocore.exceptions import ClientError
from langchain_core.runnables import RunnableLambda

from agent.extract import MailFacts, extract_many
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








def bad_answer():
    return ClientError(
        {"Error": {"Code": "ModelErrorException", "Message": "invalid sequence"}},
        "Converse",
    )






















