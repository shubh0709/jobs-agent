from datetime import date

import boto3
import pytest
from moto import mock_aws

from agent.careers import companies_from_tab, discover_companies, open_roles, read_roles
from agent.discover import KNOWN
from agent.sheet_view import ROLES_HEADER, roles_rows, sync_roles
from agent.sheets_client import SheetsClient
from agent.store import Store, create_table
from tests.test_discover import FakeWeb, Page
from tests.test_sheets import FakeSheets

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


def test_companies_come_from_the_tab_by_column_name_once_each_with_a_tier():
    companies = companies_from_tab(TAB)
    assert companies == [
        {
            "key": "acme",
            "name": "Acme",
            "tier": "A",
            "careers_url": "https://acme.com/careers",
            "connection": "Asha",
        },
        {
            "key": "beta",
            "name": "Beta Corp",
            "tier": "B",
            "careers_url": "",
            "connection": "",
        },
    ]


def test_a_tab_without_the_needed_columns_is_refused():
    with pytest.raises(ValueError, match="Company Name"):
        companies_from_tab([["Name", "Tier"], ["Acme", "A"]])
    assert companies_from_tab([]) == []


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


def test_a_dry_run_discovers_but_saves_nothing(store):
    records = discover_companies(
        web([gh_job(1)]), store, companies_from_tab(TAB), TODAY, workers=1
    )
    assert records["acme"]["recipe"]["system"] == "greenhouse"
    assert store.list("company") == []


def test_known_companies_are_not_looked_up_again_but_their_details_refresh(store):
    companies = companies_from_tab(TAB)
    discover_companies(
        web([gh_job(1)]), store, companies, TODAY, dry_run=False, workers=1
    )
    companies[0]["connection"] = "Asha, Ravi"
    second = web([])
    discover_companies(second, store, companies, TODAY, dry_run=False, workers=1)
    assert second.asked == []
    assert store.get("company", "acme")["connection"] == "Asha, Ravi"
    assert store.get("company", "acme")["recipe"]["system"] == "greenhouse"

    third = web([])
    discover_companies(
        third, store, companies, TODAY, dry_run=False, workers=1, redo=True
    )
    assert "https://acme.com/careers" in third.asked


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


def test_a_role_keeps_its_first_seen_day_and_a_closed_role_is_not_open(store):
    site = setup(store, [gh_job(1), gh_job(2)])
    read_roles(site, store, TODAY, dry_run=False, workers=1)

    next_day = date(2026, 11, 16)
    site.pages[ACME_FEED] = Page(payload={"jobs": [gh_job(1), gh_job(3)]})
    summary = read_roles(site, store, next_day, dry_run=False, workers=1)
    assert summary["new"] == ["greenhouse:acme:3"]
    assert store.get("role", "greenhouse:acme:1")["first_seen"] == "2026-11-15"
    assert store.get("role", "greenhouse:acme:1")["last_seen"] == "2026-11-16"
    assert sorted(open_roles(summary["roles"], next_day)) == [
        "greenhouse:acme:1",
        "greenhouse:acme:3",
    ]


def test_a_broken_feed_is_reported_and_does_not_stop_the_run(store):
    site = setup(store, [gh_job(1)])
    site.pages[ACME_FEED] = Page(status=500)
    summary = read_roles(site, store, TODAY, dry_run=False, workers=1)
    assert "HTTP 500" in summary["errors"]["Acme"]
    assert summary["roles"] == {}
    assert "HTTP 500" in store.get("company", "acme")["last_error"]


def test_a_dry_read_saves_nothing_and_tiers_can_be_limited(store):
    site = setup(store, [gh_job(1)])
    summary = read_roles(site, store, TODAY, workers=1)
    assert len(summary["roles"]) == 1
    assert store.list("role") == []
    assert read_roles(site, store, TODAY, tiers=("B",), workers=1)["per_company"] == {}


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


def test_a_roles_row_follows_the_header():
    [row] = roles_rows({"r1": role("acme", connection="Asha")}, {"r1": "applied"})
    assert dict(zip(ROLES_HEADER, row, strict=True)) == {
        "Posted": "2026-11-10",
        "Tier": "A",
        "Company": "acme",
        "Title": "Software Engineer",
        "Location": "Pune, India",
        "Connection": "Asha",
        "Link": "https://acme.example/job",
        "First seen": "2026-11-15",
        "My notes": "applied",
        "Key": "r1",
    }


def test_roles_sort_by_connection_then_tier_then_city_then_newest():
    rows = roles_rows(
        {
            "old": role("old", posted="2026-10-20"),
            "new": role("new", posted="2026-11-14"),
            "tier-b": role("tier-b", tier="B", posted="2026-11-14"),
            "hyd": role("hyd", location="Hyderabad, India", posted="2026-11-14"),
            "friend": role("friend", tier="B", connection="Ravi", posted="2026-10-01"),
        },
        {},
    )
    assert [row[2] for row in rows] == ["friend", "new", "old", "hyd", "tier-b"]


def test_syncing_the_roles_tab_keeps_notes():
    fake = FakeSheets()
    client = SheetsClient(fake, "sheet-id")
    assert sync_roles(client, {"r1": role("acme")}) == 1
    fake.tabs["Roles"][1][ROLES_HEADER.index("My notes")] = "asked Ravi"
    sync_roles(client, {"r1": role("acme"), "r2": role("beta")})
    by_key = {row[-1]: row for row in fake.tabs["Roles"][1:]}
    assert by_key["r1"][ROLES_HEADER.index("My notes")] == "asked Ravi"
    assert by_key["r2"][ROLES_HEADER.index("My notes")] == ""


def test_a_job_listed_twice_in_one_feed_is_counted_as_new_once(store):
    site = setup(store, [gh_job(1), gh_job(1)])
    summary = read_roles(site, store, TODAY, dry_run=False, workers=1)
    assert summary["new"] == ["greenhouse:acme:1"]
    assert len(store.list("role")) == 1


def test_a_company_without_a_readable_feed_is_looked_up_again_after_a_week(store):
    companies = companies_from_tab(TAB)
    discover_companies(
        web([gh_job(1)]), store, companies, TODAY, dry_run=False, workers=1
    )
    assert store.get("company", "beta")["recipe"]["system"] == "unknown"

    soon = web([gh_job(1)])
    discover_companies(
        soon, store, companies, date(2026, 11, 18), dry_run=False, workers=1
    )
    assert soon.asked == []

    later = web([gh_job(1)])
    discover_companies(
        later, store, companies, date(2026, 11, 22), dry_run=False, workers=1
    )
    assert any("beta" in url for url in later.asked)
    assert not any(
        "acme.com" in url for url in later.asked
    )  # readable ones are left alone


def test_a_look_that_finds_nothing_keeps_the_system_named_earlier(store):
    companies = companies_from_tab(TAB)
    icims = FakeWeb(
        {"https://acme.com/careers": Page("see https://acme.icims.com/jobs")}
    )
    discover_companies(icims, store, companies, TODAY, dry_run=False, workers=1)
    assert store.get("company", "acme")["recipe"]["system"] == "icims"

    discover_companies(
        FakeWeb({}), store, companies, TODAY, dry_run=False, workers=1, redo=True
    )
    assert store.get("company", "acme")["recipe"]["system"] == "icims"


def test_one_worker_means_the_calling_thread_does_the_looking(store):
    import threading

    seen = []

    class Recording(FakeWeb):
        def get(self, url, params=None):
            seen.append(threading.current_thread())
            return super().get(url, params)

    discover_companies(Recording({}), store, companies_from_tab(TAB), TODAY, workers=1)
    assert set(seen) == {threading.current_thread()}


def test_extra_companies_come_from_a_file_and_the_sheet_wins_on_a_clash(tmp_path):
    from agent.careers import companies_from_file, merge_companies

    file = tmp_path / "companies.toml"
    file.write_text(
        '[[company]]\nname = "Stripe"\ntier = "a"\n\n'
        '[[company]]\nname = "Acme Inc"\ntier = "A"\ncareers_url = "https://other.example"\n\n'
        '[[company]]\nname = "No Tier"\n'
    )
    extra = companies_from_file(file)
    assert [(c["name"], c["tier"]) for c in extra] == [
        ("Stripe", "A"),
        ("Acme Inc", "A"),
    ]
    merged = merge_companies(companies_from_tab(TAB), extra)
    assert [c["name"] for c in merged] == ["Acme", "Beta Corp", "Stripe"]
    assert merged[0]["connection"] == "Asha"  # the sheet's row, not the file's
    assert companies_from_file(tmp_path / "missing.toml") == []


def test_a_recipe_verified_by_hand_is_applied_without_waiting_a_week(
    store, monkeypatch
):
    companies = companies_from_tab(TAB)
    discover_companies(
        web([gh_job(1)]), store, companies, TODAY, dry_run=False, workers=1
    )
    assert store.get("company", "beta")["recipe"]["system"] == "unknown"

    monkeypatch.setitem(KNOWN, "betacorp", {"system": "amazon"})
    discover_companies(web([]), store, companies, TODAY, dry_run=False, workers=1)
    assert store.get("company", "beta")["recipe"]["system"] == "amazon"
