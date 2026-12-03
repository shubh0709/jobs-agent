from datetime import date

import boto3
import pytest
from moto import mock_aws

from agent.careers import companies_from_tab, discover_companies, read_roles
from agent.store import Store, create_table
from tests.test_discover import FakeWeb, Page

TODAY = date(2026, 11, 15)
TAB = [
    ["Company Name", "Tier", "Sector", "Careers Page URL", "connection"],
    ["Acme", "A", "Product", "https://acme.com/careers", "Asha"],
    ["Beta Corp", "b", "Product", "", ""],
    ["Acme Inc", "A", "", "https://dup.example", ""],
    ["notes row", "", "", "", ""],
    ["", "A", "", "", ""],
]
ACME_FEED = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"


def gh_job(n, title="Software Engineer", place="Pune, India", posted="2026-11-10"):
    return {
        "id": n,
        "title": title,
        "location": {"name": place},
        "absolute_url": f"https://acme.com/jobs/{n}",
        "first_published": f"{posted}T00:00:00-05:00",
        "company_name": "Acme",
    }


def web(jobs):
    return FakeWeb(
        {
            "https://acme.com/careers": Page(
                '<a href="https://boards.greenhouse.io/acme">Open positions</a>'
            ),
            ACME_FEED: Page(payload={"jobs": jobs}),
        }
    )


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        resource = boto3.resource("dynamodb", region_name="ap-south-1")
        yield Store(create_table(resource, "jobs-test"))






def test_discovery_saves_a_recipe_per_company(store):
    records = discover_companies(
        web([gh_job(1)]),
        store,
        companies_from_tab(TAB),
        TODAY,
        dry_run=False,
        workers=1,
    )
    assert records["acme"]["recipe"]["system"] == "greenhouse"
    saved = store.get("company", "acme")
    assert (saved["name"], saved["tier"], saved["connection"]) == ("Acme", "A", "Asha")
    assert saved["recipe"]["board"] == "acme"
    assert saved["discovered_on"] == "2026-11-15"
    assert store.get("company", "beta")["recipe"]["system"] == "unknown"






def setup(store, jobs):
    site = web(jobs)
    discover_companies(
        site, store, companies_from_tab(TAB), TODAY, dry_run=False, workers=1
    )
    return site


def test_reading_keeps_only_relevant_jobs_and_saves_them_as_roles(store):
    jobs = [
        gh_job(1),
        gh_job(2, title="Sales Engineer"),
        gh_job(3, place="Tokyo, Japan"),
        gh_job(4, posted="2026-08-01"),
    ]
    summary = read_roles(setup(store, jobs), store, TODAY, dry_run=False, workers=1)
    assert summary["per_company"] == {"Acme": {"feed": 4, "relevant": 1}}
    assert summary["new"] == ["greenhouse:acme:1"]
    role = store.get("role", "greenhouse:acme:1")
    assert role.pop("searched_at")
    assert role == {
        "kind": "role",
        "id": "greenhouse:acme:1",
        "company_key": "acme",
        "company": "Acme",
        "tier": "A",
        "connection": "Asha",
        "title": "Software Engineer",
        "location": "Pune, India",
        "url": "https://acme.com/jobs/1",
        "posted": "2026-11-10",
        "system": "greenhouse",
        "first_seen": "2026-11-15",
        "last_seen": "2026-11-15",
        "first_seen_at": "",
    }
    assert store.get("company", "acme")["last_read_on"] == "2026-11-15"






def test_a_broken_feed_is_reported_and_does_not_stop_the_run(store):
    site = setup(store, [gh_job(1)])
    site.pages[ACME_FEED] = Page(status=500)
    summary = read_roles(site, store, TODAY, dry_run=False, workers=1)
    assert "HTTP 500" in summary["errors"]["Acme"]
    assert summary["roles"] == {}
    assert "HTTP 500" in store.get("company", "acme")["last_error"]




def role(company, tier="A", connection="", location="Pune, India", posted="2026-11-10"):
    return {
        "company": company,
        "tier": tier,
        "connection": connection,
        "title": "Software Engineer",
        "location": location,
        "url": f"https://{company}.example/job",
        "posted": posted,
        "first_seen": "2026-11-15",
    }


















