import json

import boto3
import pytest
from langchain_core.runnables import RunnableLambda
from moto import mock_aws

import lambda_function
from agent.job_details import describe, to_text
from agent.runtime import suggest_tweaks
from agent.store import Store, create_table
from agent.tailor import (
    Suggestions,
    Tweak,
    mentions,
    skills_section,
    split_keywords,
    suggest,
)
from tests.test_dashboard import DraftingLambda, call, signed_in
from tests.test_discover import FakeWeb, Page
from tests.test_job import CONTEXT, setup_parameters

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


def test_html_is_turned_into_readable_text():
    markup = "<p>Build &amp; run</p><script>var x = 1;</script><ul><li>Java</li></ul>&lt;b&gt;bold&lt;/b&gt;"
    assert to_text(markup) == "Build & run Java bold"


FULL = """EXPERIENCE
- Built an event-driven service in Java with Kafka and React on AWS, using TDD and CI/CD.

TECHNICAL SKILLS
Backend: Java, Spring Boot, Node.js, Kafka
Practices: TDD

EDUCATION
B.E. in Information Technology
"""


@pytest.mark.parametrize(
    "keyword",
    [
        "ReactJS",
        "Test-Driven Development (TDD)",
        "CI/CD pipelines",
        "OpenShift/Kafka",
        "Node JS",
        "Spring Boot",
        "AWS",
    ],
)
def test_a_keyword_written_differently_still_counts_as_in_the_resume(keyword):
    assert mentions(FULL, keyword)


@pytest.mark.parametrize(
    "keyword",
    [
        "Kubernetes",
        "REST APIs",
        "JavaScript",
        "Go",
        "Oracle/PostgreSQL",
        "development tools",
    ],
)
def test_a_keyword_the_resume_lacks_is_not_matched_by_a_lookalike(keyword):
    assert not mentions(FULL, keyword)


def test_keywords_are_split_by_what_the_resume_actually_contains():
    present, missing = split_keywords(
        ["Java", "NodeJS", "Kubernetes", "java", " Go ", ""], RESUME
    )
    assert present == ["Java", "NodeJS"]
    assert missing == ["Kubernetes", "Go"]


def test_the_skills_section_is_told_apart_from_the_rest():
    skills, rest = skills_section(FULL)
    assert "Spring Boot" in skills and "EDUCATION" not in skills
    assert "event-driven" in rest and "Spring Boot" not in rest
    assert skills_section("No headings here") == ("", "No headings here")


def test_skills_advice_is_computed_from_the_resume_not_taken_from_the_model():
    def answer(_request):
        return Suggestions(
            fit="partial",
            summary="ok",
            jd_keywords=["React", "Spring Boot", "Kafka", "Kubernetes"],
        )

    result = suggest(RunnableLambda(answer), FULL, "Engineer", "Acme", LONG)
    assert result["skills_to_add"] == ["React"]  # used in a bullet, missing from Skills
    assert result["skills_without_evidence"] == [
        "Spring Boot"
    ]  # in Skills, no bullet shows it
    assert result["keywords_missing"] == ["Kubernetes"]


def test_tweaks_and_mismatches_that_contradict_the_resume_are_dropped():
    result = suggest(model(), RESUME, "Backend Engineer", "Acme", LONG)
    assert result["fit"] == "partial" and result["summary"] == "Good backend match."
    assert result["keywords_in_resume"] == ["Java", "Kafka", "NodeJS", "DynamoDB"]
    assert result["keywords_missing"] == ["Kubernetes", "Go"]
    # The Kubernetes tweak would add something the resume does not have.
    assert [t["keyword"] for t in result["experience_tweaks"]] == ["Kafka"]
    # "5 years of Java" names a skill the resume has, so it is not listed as a mismatch.
    assert result["mismatches"] == ["Kubernetes in production"]


def test_a_workday_description_comes_from_its_job_detail_address():
    api = "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Ext/job/IND-Pune/Backend-Engineer_R1"
    web = FakeWeb(
        {api: Page(payload={"jobPostingInfo": {"jobDescription": f"<p>{LONG}</p>"}})}
    )
    assert describe(web, WORKDAY_ROLE).startswith("We need a backend engineer")
    assert web.asked == [api]


def test_a_failed_lookup_falls_back_to_the_jobs_web_page_and_a_shell_page_gives_nothing():
    page = FakeWeb(
        {WORKDAY_ROLE["url"]: Page(f"<html><body><h1>Backend</h1>{LONG}</body></html>")}
    )
    assert "backend engineer" in describe(page, WORKDAY_ROLE)
    shell = FakeWeb({WORKDAY_ROLE["url"]: Page("<html><div id=app></div></html>")})
    assert describe(shell, WORKDAY_ROLE) == ""
    assert describe(FakeWeb({}), {**WORKDAY_ROLE, "system": "custom"}) == ""


def web_with_description():
    api = "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Ext/job/IND-Pune/Backend-Engineer_R1"
    return FakeWeb({api: Page(payload={"jobPostingInfo": {"jobDescription": LONG}})})


def test_suggestions_are_made_once_and_then_served_from_the_store(store):
    calls = []
    first = suggest_tweaks(
        {},
        WORKDAY_ROLE["id"],
        store=store,
        http=web_with_description(),
        tailor=model(calls),
    )
    assert first["ok"] and first["keywords_missing"] == ["Kubernetes", "Go"]
    assert calls[0]["title"] == "Backend Engineer" and calls[0]["resume"] == RESUME
    again = suggest_tweaks(
        {}, WORKDAY_ROLE["id"], store=store, http=FakeWeb({}), tailor=model(calls)
    )
    assert again == first and len(calls) == 1


def test_an_unreadable_job_asks_for_the_description_and_a_pasted_one_is_used(store):
    calls = []
    blocked = suggest_tweaks(
        {}, WORKDAY_ROLE["id"], store=store, http=FakeWeb({}), tailor=model(calls)
    )
    assert (
        blocked["ok"] is False and blocked["needs_description"] is True and calls == []
    )
    pasted = suggest_tweaks(
        {}, WORKDAY_ROLE["id"], LONG, store=store, http=FakeWeb({}), tailor=model(calls)
    )
    assert pasted["ok"] and "backend engineer" in calls[0]["description"]


def test_a_missing_role_or_resume_is_explained_not_raised(store):
    assert (
        suggest_tweaks({}, "gone", store=store, http=FakeWeb({}), tailor=model())["ok"]
        is False
    )
    store.delete("profile", "resume")
    reply = suggest_tweaks(
        {}, WORKDAY_ROLE["id"], store=store, http=FakeWeb({}), tailor=model()
    )
    assert "resume" in reply["error"]


def test_the_tailor_task_is_routed_and_the_dashboard_passes_the_answer_on(
    dashboard_store,
):
    setup_parameters()
    asked = []

    def tailor(_env, role_id, description):
        asked.append((role_id, description))
        return {"ok": True, "fit": "strong"}

    event = {"task": "tailor", "id": "workday:acme/Ext:R1", "description": "pasted"}
    reply = lambda_function.handler(
        event, CONTEXT, env={"PARAM_PREFIX": "/jobs-agent"}, tailor=tailor
    )
    assert reply == {"ok": True, "fit": "strong"} and asked == [
        ("workday:acme/Ext:R1", "pasted")
    ]

    client = DraftingLambda({"ok": True, "fit": "strong"})
    body = json.dumps({"id": "workday:acme/Ext:R1"})
    page = call(
        dashboard_store, "POST", "/api/tailor", body, cookie=signed_in(), client=client
    )
    assert json.loads(page["body"]) == {"ok": True, "fit": "strong"}
    assert json.loads(client.calls[0]["Payload"]) == {
        "task": "tailor",
        "id": "workday:acme/Ext:R1",
        "description": "",
    }
    assert (
        call(dashboard_store, "POST", "/api/tailor", body, client=client)["statusCode"]
        == 401
    )


def test_a_short_word_is_not_found_inside_another_word():
    assert not mentions("Used MongoDB and Django on a cargo system", "Go")
    assert mentions("Services written in Go and Java", "Go")
    assert mentions("Built with SpringBoot", "Spring Boot")


@pytest.mark.parametrize(
    ("text", "keyword"),
    [
        ("Skills: RAG, LLM, MCP", "retrieval-augmented generation"),
        ("Skills: RAG, LLM, MCP", "large language models"),
        ("Deployed on Kubernetes", "K8s"),
        ("Infrastructure as Code with Terraform", "IaC"),
        ("Practices: TDD", "Test Driven Development"),
        ("Cloud: AWS", "Amazon Web Services (AWS)"),
    ],
)
def test_an_abbreviation_and_its_long_form_are_the_same_keyword(text, keyword):
    assert mentions(text, keyword)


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
