
import boto3
import pytest
from langchain_core.runnables import RunnableLambda
from moto import mock_aws

from agent.store import Store, create_table
from agent.tailor import (
    Suggestions,
    Tweak,
    suggest,
)
from tests.test_discover import FakeWeb, Page

RESUME = (
    "Built services in Java, Spring Boot and Node.js on AWS. Used DynamoDB and Kafka."
)
LONG = "We need a backend engineer with Java, Kafka and Kubernetes. " * 12
WORKDAY_ROLE = {
    "id": "workday:acme/Ext:R1",
    "system": "workday",
    "company": "Acme",
    "title": "Backend Engineer",
    "url": "https://acme.wd5.myworkdayjobs.com/Ext/job/IND-Pune/Backend-Engineer_R1",
}


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        store = Store(
            create_table(boto3.resource("dynamodb", region_name="ap-south-1"), "t")
        )
        store.put(
            "role",
            WORKDAY_ROLE["id"],
            {k: v for k, v in WORKDAY_ROLE.items() if k != "id"},
        )
        store.put("profile", "resume", {"text": RESUME})
        yield store


def model(calls=None):
    def answer(request):
        if calls is not None:
            calls.append(request)
        return Suggestions(
            fit="partial",
            summary=" Good backend match. ",
            jd_keywords=[
                "Java",
                "Kafka",
                "Kubernetes",
                "NodeJS",
                "java",
                "Go",
                "DynamoDB",
            ],
            experience_tweaks=[
                Tweak(
                    where="Built services",
                    keyword="Kafka",
                    change="Name Kafka in this bullet.",
                ),
                Tweak(
                    where="Built services",
                    keyword="Kubernetes",
                    change="Say you ran it on Kubernetes.",
                ),
            ],
            mismatches=["Kubernetes in production", "5 years of Java"],
        )

    return RunnableLambda(answer)




FULL = """EXPERIENCE
- Built an event-driven service in Java with Kafka and React on AWS, using TDD and CI/CD.

TECHNICAL SKILLS
Backend: Java, Spring Boot, Node.js, Kafka
Practices: TDD

EDUCATION
B.E. in Information Technology
"""


















def web_with_description():
    api = "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Ext/job/IND-Pune/Backend-Engineer_R1"
    return FakeWeb({api: Page(payload={"jobPostingInfo": {"jobDescription": LONG}})})
















def test_a_tweak_that_slips_in_something_the_resume_lacks_is_dropped():
    def answer(_request):
        return Suggestions(
            fit="partial",
            summary="ok",
            jd_keywords=["CI/CD", "GitLab", "Kafka"],
            experience_tweaks=[
                Tweak(
                    where="Built an event-driven",
                    keyword="CI/CD",
                    change="Expand CI/CD to include GitLab.",
                ),
                Tweak(
                    where="Built an event-driven",
                    keyword="Kafka",
                    change="Lead the bullet with Kafka.",
                ),
            ],
        )

    result = suggest(RunnableLambda(answer), FULL, "Engineer", "Acme", LONG)
    assert [t["keyword"] for t in result["experience_tweaks"]] == ["Kafka"]
