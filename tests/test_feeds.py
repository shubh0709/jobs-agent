from datetime import date

import pytest

from agent.feeds import (
    FeedError,
    Job,
    can_read,
    count_jobs,
    india_filter,
    read_jobs,
    workday_posted,
)
from agent.job_filter import (
    is_fresh,
    is_in_india,
    is_preferred_city,
    is_software_role,
    relevant,
)

TODAY = date(2026, 11, 15)


class Response:
    def __init__(self, payload, status=200):
        self._payload, self.status_code = payload, status

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class FakeHttp:
    """Answers each request from a queue and records what was asked."""

    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, params=None):
        self.calls.append(("GET", url, params))
        return self.responses.pop(0)

    def post(self, url, json=None):
        self.calls.append(("POST", url, json))
        return self.responses.pop(0)


def test_greenhouse_jobs_are_read_from_the_board_feed():
    http = FakeHttp(
        Response(
            {
                "jobs": [
                    {
                        "id": 6918763002,
                        "title": "Software Engineer ",
                        "location": {"name": "Bengaluru, India; Mumbai, India"},
                        "absolute_url": "https://databricks.com/job?gh_jid=6918763002",
                        "updated_at": "2026-11-13T15:13:15-05:00",
                        "first_published": "2026-11-01T05:19:55-05:00",
                    }
                ]
            }
        )
    )
    recipe = {"system": "greenhouse", "board": "databricks"}
    assert read_jobs(http, recipe, "Databricks", TODAY) == [
        Job(
            id="greenhouse:databricks:6918763002",
            company="Databricks",
            title="Software Engineer",
            location="Bengaluru, India; Mumbai, India",
            url="https://databricks.com/job?gh_jid=6918763002",
            posted="2026-11-01",
            system="greenhouse",
        )
    ]
    assert http.calls == [
        ("GET", "https://boards-api.greenhouse.io/v1/boards/databricks/jobs", None)
    ]


def test_lever_jobs_use_all_locations_and_the_created_time():
    http = FakeHttp(
        Response(
            [
                {
                    "id": "7741921b",
                    "text": "Senior Full-stack Engineer",
                    "categories": {
                        "location": "Remote (India)",
                        "allLocations": ["Remote (India)", "Bengaluru"],
                    },
                    "hostedUrl": "https://jobs.lever.co/Sprinto/7741921b",
                    "createdAt": 1794700800000,  # 2026-11-15 00:00 UTC
                }
            ]
        )
    )
    [job] = read_jobs(http, {"system": "lever", "board": "Sprinto"}, "Sprinto", TODAY)
    assert job.id == "lever:Sprinto:7741921b"
    assert job.location == "Remote (India); Bengaluru"
    assert job.posted == "2026-11-15"
    assert http.calls[0][2] == {"mode": "json"}


def test_ashby_skips_unlisted_jobs_and_joins_secondary_locations():
    http = FakeHttp(
        Response(
            {
                "jobs": [
                    {
                        "id": "a1",
                        "title": " Software Engineer, Cloud",
                        "location": "Bengaluru",
                        "secondaryLocations": [{"location": "Remote (India)"}],
                        "publishedAt": "2026-11-07T17:12:35.753+00:00",
                        "jobUrl": "https://jobs.ashbyhq.com/acme/a1",
                        "isListed": True,
                    },
                    {"id": "a2", "title": "Hidden", "isListed": False},
                ]
            }
        )
    )
    [job] = read_jobs(http, {"system": "ashby", "board": "acme"}, "Acme", TODAY)
    assert (job.title, job.location, job.posted) == (
        "Software Engineer, Cloud",
        "Bengaluru; Remote (India)",
        "2026-11-07",
    )


def smart_page(ids, total):
    return Response(
        {
            "totalFound": total,
            "content": [
                {
                    "id": str(i),
                    "name": f"Engineer {i}",
                    "location": {"city": "bangalore", "country": "in"},
                    "releasedDate": "2026-11-13T09:28:51.209Z",
                }
                for i in ids
            ],
        }
    )


def test_smartrecruiters_asks_for_india_and_follows_pages():
    http = FakeHttp(smart_page(range(100), 150), smart_page(range(100, 150), 150))
    jobs = read_jobs(
        http, {"system": "smartrecruiters", "board": "Bosch"}, "Bosch", TODAY
    )
    assert len(jobs) == 150
    assert jobs[0].location == "Bangalore, IN"
    assert jobs[0].url == "https://jobs.smartrecruiters.com/Bosch/0"
    assert [call[2]["offset"] for call in http.calls] == [0, 100]
    assert all(call[2]["country"] == "in" for call in http.calls)


def workday_page(count, total, start=0):
    return Response(
        {
            "total": total,
            "jobPostings": [
                {
                    "title": f"Software Engineer {start + i}",
                    "externalPath": f"/job/IND-Pune/Software-Engineer_R{start + i}",
                    "locationsText": "IND-Pune",
                    "postedOn": "Posted 3 Days Ago",
                    "bulletFields": [f"R{start + i}"],
                }
                for i in range(count)
            ],
        }
    )


WORKDAY = {
    "system": "workday",
    "host": "acme.wd1.myworkdayjobs.com",
    "tenant": "acme",
    "site": "External",
}


def facets_page(*facets):
    return Response({"total": 2000, "jobPostings": [], "facets": list(facets)})


COUNTRY = {
    "facetParameter": "Country",
    "values": [
        {"descriptor": "India", "id": "c-in"},
        {"descriptor": "Japan", "id": "c-jp"},
    ],
}
OFFICES = {
    "facetParameter": "locationMainGroup",
    "values": [
        {
            "facetParameter": "locations",
            "values": [
                {"descriptor": "Pune, India", "id": "o-pune"},
                {"descriptor": "Bangalore, India", "id": "o-blr"},
                {"descriptor": "Tokyo, Japan", "id": "o-tokyo"},
            ],
        }
    ],
}


def test_the_india_filter_prefers_a_country_value_over_offices():
    assert india_filter([OFFICES, COUNTRY]) == {"Country": ["c-in"]}


def test_without_a_country_value_every_indian_office_is_selected():
    assert india_filter([OFFICES]) == {"locations": ["o-pune", "o-blr"]}


def test_a_site_with_no_location_values_has_no_india_filter():
    time_type = {
        "facetParameter": "timeType",
        "values": [{"descriptor": "Full time", "id": "f"}],
    }
    assert india_filter([time_type]) == {}


def test_workday_applies_the_india_filter_and_builds_links_and_dates():
    http = FakeHttp(
        facets_page(COUNTRY), workday_page(20, 25), workday_page(5, 0, start=20)
    )
    jobs = read_jobs(http, WORKDAY, "Acme", TODAY)
    assert len(jobs) == 25  # the second page reports total 0, as Workday does
    assert jobs[0] == Job(
        id="workday:acme/External:R0",
        company="Acme",
        title="Software Engineer 0",
        location="IND-Pune",
        url="https://acme.wd1.myworkdayjobs.com/External/job/IND-Pune/Software-Engineer_R0",
        posted="2026-11-12",
        system="workday",
    )
    endpoint = "https://acme.wd1.myworkdayjobs.com/wday/cxs/acme/External/jobs"
    assert [(method, url) for method, url, _ in http.calls] == [("POST", endpoint)] * 3
    bodies = [body for *_, body in http.calls]
    assert bodies[0] == {
        "appliedFacets": {},
        "limit": 20,
        "offset": 0,
        "searchText": "",
    }
    assert bodies[1] == {
        "appliedFacets": {"Country": ["c-in"]},
        "limit": 20,
        "offset": 0,
        "searchText": "",
    }
    assert bodies[2]["offset"] == 20


def test_a_filtered_job_listed_as_several_locations_is_marked_as_india():
    page = Response(
        {
            "total": 1,
            "jobPostings": [
                {
                    "title": "Engineer",
                    "externalPath": "/job/x/E_R1",
                    "locationsText": "3 Locations",
                }
            ],
        }
    )
    [job] = read_jobs(FakeHttp(facets_page(COUNTRY), page), WORKDAY, "Acme", TODAY)
    assert job.location == "3 Locations (India)"


def test_workday_falls_back_to_a_text_search_when_there_is_no_location_filter():
    http = FakeHttp(facets_page(), workday_page(3, 3))
    assert len(read_jobs(http, WORKDAY, "Acme", TODAY)) == 3
    assert http.calls[1][2]["searchText"] == "India"
    assert http.calls[1][2]["appliedFacets"] == {}


def test_workday_stops_at_the_page_cap_on_a_huge_board():
    pages = [workday_page(20, 5000, start=n * 20) for n in range(40)]
    http = FakeHttp(facets_page(COUNTRY), *pages)
    assert len(read_jobs(http, WORKDAY, "Acme", TODAY)) == 15 * 20


def test_workday_posting_dates_are_worked_out_from_today():
    assert workday_posted("Posted Today", TODAY) == "2026-11-15"
    assert workday_posted("Posted Yesterday", TODAY) == "2026-11-14"
    assert workday_posted("Posted 26 Days Ago", TODAY) == "2026-10-20"
    assert workday_posted("Posted 30+ Days Ago", TODAY) == "2026-10-16"
    assert workday_posted("", TODAY) == ""


def test_a_feed_that_fails_or_returns_junk_raises_a_clear_error():
    recipe = {"system": "greenhouse", "board": "gone"}
    with pytest.raises(FeedError, match="HTTP 404"):
        read_jobs(FakeHttp(Response({}, status=404)), recipe, "Gone", TODAY)
    with pytest.raises(FeedError, match="did not return JSON"):
        read_jobs(FakeHttp(Response(ValueError("no json"))), recipe, "Gone", TODAY)


def test_only_known_systems_can_be_read_():
    assert can_read({"system": "lever", "board": "x"})
    assert not can_read({"system": "icims", "url": "https://x"})
    assert not can_read(None)
    with pytest.raises(FeedError, match="No reader"):
        read_jobs(FakeHttp(), {"system": "icims"}, "X", TODAY)


@pytest.mark.parametrize(
    "title",
    [
        "Software Engineer II",
        "Senior Backend Developer",
        "Full Stack Engineer",
        "Member of Technical Staff",
        "AI Engineer - Agentic Systems",
        "Forward Deployed Engineer",
        "Staff Software Engineer",
        "Java Developer",
        "Senior Engineer",
        "Engineer II",
        "Lead Engineer - III",
        "Senior DevOps Engineer",
        "Cloud Developer III",
        "Applications Development Senior Programmer Analyst",
        "Application Engineering Lead - Assistant Vice President",
        "Software Engineer - Flink",
        "Senior Golang Engineer - GenAI Platforms",
    ],
)
def test_software_roles_are_kept(title):
    assert is_software_role(title)


@pytest.mark.parametrize(
    "title",
    [
        "IC Design Engineer",
        "Memory Design Engineer",
        "Vice President, Software Engineering",
        "Manager, Software Engineering",
        "Software Engineering Intern",
        "QA Engineer",
        "Sales Engineer",
        "Principal Engineer",
        "Account Executive",
        "Technical Support Engineer",
        "Firmware Engineer",
        "Project Engineer",
        "Service Engineer",
        "Design Engineer- BMS Controls",
        "Application Engineer -Fire Suppression",
        "Lead Product Engineer",
        "Senior GPU Memory Subsystem Architect",
        "L2/L3 Datapath Engineer for DNX based platform",
        "Lead Education Application Engineer (RF/Microwave)",
        "Software Engineering Vice President",
        "Sr. Advanced Services Consulting Engineer",
    ],
)
def test_roles_that_are_clearly_not_for_the_owner_are_dropped(title):
    assert not is_software_role(title)


@pytest.mark.parametrize(
    "location",
    [
        "Pune, Maharashtra, India",
        "IND-Bangalore Electronic City",
        "Bengaluru",
        "Bangalore, IN",
        "Remote (India)",
        "Remote",
        "",
    ],
)
def test_india_and_unqualified_remote_locations_are_kept(location):
    assert is_in_india(location)


@pytest.mark.parametrize(
    "location",
    ["Tokyo, Japan", "Remote (US)", "USA-Mendota Heights", "London, UK", "2 Locations"],
)
def test_locations_elsewhere_are_dropped(location):
    assert not is_in_india(location)


def test_preferred_cities_are_pune_bengaluru_and_remote():
    assert is_preferred_city("IND-Pune")
    assert is_preferred_city("Bangalore, IN")
    assert is_preferred_city("Remote (India)")
    assert not is_preferred_city("Hyderabad, India")


def test_freshness_keeps_recent_and_undated_jobs():
    assert is_fresh("2026-11-10", TODAY, 14)
    assert not is_fresh("2026-10-01", TODAY, 14)
    assert is_fresh("", TODAY, 14)
    assert is_fresh("2020-01-01", TODAY, None)


def test_relevant_applies_role_location_and_freshness_together():
    def job(n, title, location, posted="2026-11-10"):
        return Job(
            id=str(n), company="Acme", title=title, location=location, posted=posted
        )

    jobs = [
        job(1, "Software Engineer", "Pune, India"),
        job(2, "Software Engineer", "Tokyo, Japan"),
        job(3, "Sales Engineer", "Pune, India"),
        job(4, "Backend Developer", "Bengaluru", posted="2026-09-01"),
    ]
    assert [j.id for j in relevant(jobs, TODAY, max_age_days=30)] == ["1"]
    assert [j.id for j in relevant(jobs, TODAY)] == ["1", "4"]


def oracle_page(ids, total, country="IN"):
    return Response(
        {
            "items": [
                {
                    "TotalJobsCount": total,
                    "requisitionList": [
                        {
                            "Id": str(i),
                            "Title": f"Software Engineer {i} ",
                            "PostedDate": "2026-11-13",
                            "PrimaryLocation": "Bengaluru, Karnataka, India",
                            "PrimaryLocationCountry": country,
                            "secondaryLocations": [
                                {"Name": "Pune, Maharashtra, India"}
                            ],
                        }
                        for i in ids
                    ],
                }
            ]
        }
    )


def oracle_places(*places):
    return Response(
        {"items": [{"locationsFacet": [{"Id": i, "Name": n} for i, n in places]}]}
    )


ORACLE = {"system": "oracle", "host": "jpmc.fa.oraclecloud.com", "site": "CX_1001"}


def test_oracle_applies_the_india_location_and_follows_pages():
    http = FakeHttp(
        oracle_places((1, "United States"), (300, "India"), (301, "Karnataka, India")),
        oracle_page(range(100), 130),
        oracle_page(range(100, 130), 130),
    )
    jobs = read_jobs(http, ORACLE, "JPMorgan Chase", TODAY)
    assert len(jobs) == 130
    assert jobs[0] == Job(
        id="oracle:jpmc/CX_1001:0",
        company="JPMorgan Chase",
        title="Software Engineer 0",
        location="Bengaluru, Karnataka, India; Pune, Maharashtra, India",
        url="https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/job/0",
        posted="2026-11-13",
        system="oracle",
    )
    finders = [params["finder"] for _, _, params in http.calls]
    assert (
        "siteNumber=CX_1001" in finders[0]
        and "selectedLocationsFacet" not in finders[0]
    )
    assert finders[1].endswith("sortBy=POSTING_DATES_DESC,selectedLocationsFacet=300")
    assert "limit=100,offset=100" in finders[2]


def test_oracle_without_an_india_location_keeps_only_jobs_with_the_india_country_code():
    http = FakeHttp(
        oracle_places((1, "United States")), oracle_page([1, 2], 2, country="US")
    )
    assert read_jobs(http, ORACLE, "Acme", TODAY) == []
    http = FakeHttp(oracle_places(), oracle_page([1], 1, country="IN"))
    assert len(read_jobs(http, ORACLE, "Acme", TODAY)) == 1


def test_an_oracle_site_that_returns_nothing_is_an_error():
    with pytest.raises(FeedError, match="no result set"):
        read_jobs(FakeHttp(Response({"items": []})), ORACLE, "Acme", TODAY)


def eightfold_page(ids, count):
    return Response(
        {
            "data": {
                "count": count,
                "positions": [
                    {
                        "id": i,
                        "name": "Senior Software Engineer ",
                        "locations": [
                            "India, Telangana, Hyderabad",
                            "India, Uttar Pradesh, Noida",
                        ],
                        "postedTs": 1794700800,  # 2026-11-15 00:00 UTC
                        "positionUrl": f"/careers/job/{i}",
                    }
                    for i in ids
                ],
            }
        }
    )


EIGHTFOLD = {
    "system": "eightfold",
    "base": "https://apply.careers.microsoft.com",
    "domain": "microsoft.com",
}


def test_eightfold_asks_for_india_newest_first_and_follows_pages():
    http = FakeHttp(eightfold_page(range(10), 14), eightfold_page(range(10, 14), 14))
    jobs = read_jobs(http, EIGHTFOLD, "Microsoft", TODAY)
    assert len(jobs) == 14
    assert jobs[0] == Job(
        id="eightfold:microsoft.com:0",
        company="Microsoft",
        title="Senior Software Engineer",
        location="India, Telangana, Hyderabad; India, Uttar Pradesh, Noida",
        url="https://apply.careers.microsoft.com/careers/job/0",
        posted="2026-11-15",
        system="eightfold",
    )
    _, url, params = http.calls[0]
    assert url == "https://apply.careers.microsoft.com/api/pcsx/search"
    assert params == {
        "domain": "microsoft.com",
        "query": "",
        "location": "India",
        "start": 0,
        "sort_by": "timestamp",
    }
    assert http.calls[1][2]["start"] == 10


def test_amazon_reads_india_jobs_newest_first():
    page = Response(
        {
            "hits": 1,
            "jobs": [
                {
                    "id_icims": "10604005",
                    "title": "Software Development Engineer, CS ARIA",
                    "normalized_location": "Hyderabad, Telangana, IND",
                    "posted_date": "November 13, 2026",
                    "job_path": "/en/jobs/10604005/software-development-engineer-cs-aria",
                }
            ],
        }
    )
    http = FakeHttp(page)
    assert read_jobs(http, {"system": "amazon"}, "Amazon", TODAY) == [
        Job(
            id="amazon:jobs:10604005",
            company="Amazon",
            title="Software Development Engineer, CS ARIA",
            location="Hyderabad, Telangana, IND",
            url="https://www.amazon.jobs/en/jobs/10604005/software-development-engineer-cs-aria",
            posted="2026-11-13",
            system="amazon",
        )
    ]
    assert http.calls[0][2]["normalized_country_code[]"] == "IND"
    assert http.calls[0][2]["sort"] == "recent"


def test_an_amazon_date_that_is_not_a_date_is_left_blank():
    page = Response(
        {"hits": 1, "jobs": [{"id_icims": "1", "title": "SDE", "posted_date": "soon"}]}
    )
    assert (
        read_jobs(FakeHttp(page), {"system": "amazon"}, "Amazon", TODAY)[0].posted == ""
    )


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr("agent.feeds.time.sleep", lambda _seconds: None)


def test_eightfold_keeps_what_it_read_when_a_later_page_is_rate_limited():
    http = FakeHttp(eightfold_page(range(10), 50), Response({}, status=429))
    assert len(read_jobs(http, EIGHTFOLD, "Microsoft", TODAY)) == 10
    with pytest.raises(FeedError, match="HTTP 429"):
        read_jobs(FakeHttp(Response({}, status=429)), EIGHTFOLD, "Microsoft", TODAY)


def test_a_recipe_missing_its_identifiers_cannot_be_read():
    assert not can_read({"system": "eightfold", "found_at": "https://jobs.hp.com/"})
    assert not can_read({"system": "oracle", "host": "x.oraclecloud.com"})
    assert not can_read({"system": "workday", "host": "a", "tenant": "b"})
    assert can_read({"system": "amazon"})
    assert can_read({"system": "eightfold", "base": "https://x", "domain": "x.com"})


class TextResponse:
    def __init__(self, text, status=200):
        self.text, self.status_code = text, status


def test_atlassian_jobs_come_from_its_own_feed():
    feed = [
        {
            "id": 25482,
            "title": " Senior Backend Engineer ",
            "locations": [
                "Bengaluru - India - Bengaluru, 560001 India",
                "Remote - India - Remote",
            ],
            "applyUrl": "https://careers.example/jobs/25482/job?mode=apply",
            "portalJobPost": {
                "portalUrl": "https://careers.example/jobs/25482/job",
                "updatedDate": "2026-11-11 06:48 AM",
            },
        }
    ]
    [job] = read_jobs(
        FakeHttp(Response(feed)), {"system": "atlassian"}, "Atlassian", TODAY
    )
    assert job == Job(
        id="atlassian:jobs:25482",
        company="Atlassian",
        title="Senior Backend Engineer",
        location="Bengaluru - India - Bengaluru, 560001 India; Remote - India - Remote",
        url="https://careers.example/jobs/25482/job",
        posted="2026-11-11",
        system="atlassian",
    )


def test_a_rippling_board_gives_titles_places_and_links_without_dates():
    feed = [
        {
            "uuid": "ef0b",
            "name": " Software Engineer II ",
            "url": "https://ats.rippling.com/rippling/jobs/ef0b",
            "workLocation": {"label": "Bangalore, India"},
        }
    ]
    http = FakeHttp(Response(feed))
    [job] = read_jobs(
        http, {"system": "rippling", "board": "rippling"}, "Rippling", TODAY
    )
    assert (job.id, job.title, job.location, job.posted) == (
        "rippling:rippling:ef0b",
        "Software Engineer II",
        "Bangalore, India",
        "",
    )
    assert (
        http.calls[0][1]
        == "https://api.rippling.com/platform/api/ats/v1/board/rippling/jobs"
    )


def sf_page(ids, total=30):
    rows = "".join(
        f'<tr class="data-row clickable"><td class="colTitle"><span class="jobTitle hidden-phone">'
        f'<a href="/job/Bengaluru-Engineer-KA/{i}/" class="jobTitle-link">Engineer &amp; Lead {i}</a></span>'
        f'<span class="jobLocation"> Bengaluru, India, KA, IN </span><span class="jobDate visible-phone">Nov 13, 2026 </span></td></tr>'
        for i in ids
    )
    return TextResponse(
        f"<p>Results <b>1 – 25</b> of <b>{total}</b></p><table>{rows}</table>"
    )


def test_successfactors_reads_india_search_pages_newest_first():
    http = FakeHttp(sf_page(range(25)), sf_page(range(25, 30)))
    recipe = {"system": "successfactors", "base": "https://careers.acme.example/"}
    jobs = read_jobs(http, recipe, "Acme", TODAY)
    assert len(jobs) == 30
    assert jobs[0] == Job(
        id="successfactors:careers.acme.example:0",
        company="Acme",
        title="Engineer & Lead 0",
        location="Bengaluru, India, KA, IN",
        url="https://careers.acme.example/job/Bengaluru-Engineer-KA/0/",
        posted="2026-11-13",
        system="successfactors",
    )
    _, url, params = http.calls[0]
    assert url == "https://careers.acme.example/search/"
    assert (params["locationsearch"], params["startrow"], params["sortDirection"]) == (
        "India",
        0,
        "desc",
    )
    assert http.calls[1][2]["startrow"] == 25
    with pytest.raises(FeedError, match="HTTP 403"):
        read_jobs(FakeHttp(TextResponse("", status=403)), recipe, "Acme", TODAY)


def tb_page(jobs):
    items = "".join(
        f'<li><a href="/job/{city}/software-engineer/33099/{i}" data-job-id="{i}"><h2>Software Engineer {i}</h2>'
        f'<span class="job-location">{place}</span></a></li>'
        for i, city, place in jobs
    )
    return Response(
        {"results": f"<section><ul>{items}</ul></section>", "hasJobs": True}
    )


def test_a_talentbrew_site_is_paged_through_and_only_indian_cities_are_kept():
    http = FakeHttp(
        tb_page(
            [
                (1, "bengaluru", "Bengaluru, India"),
                (2, "cambridge", "Cambridge, United Kingdom"),
                (3, "pune", ""),
            ]
        )
    )
    recipe = {"system": "talentbrew", "base": "https://careers.arm.com"}
    jobs = read_jobs(http, recipe, "ARM", TODAY)
    assert [(j.id, j.title, j.location) for j in jobs] == [
        ("talentbrew:careers.arm.com:1", "Software Engineer 1", "Bengaluru, India"),
        ("talentbrew:careers.arm.com:3", "Software Engineer 3", "Pune, India"),
    ]
    assert (
        jobs[0].url == "https://careers.arm.com/job/bengaluru/software-engineer/33099/1"
    )
    assert (
        http.calls[0][2]["RecordsPerPage"] == 100
        and http.calls[0][2]["CurrentPage"] == 1
    )


def test_the_new_feeds_can_be_counted_before_they_are_trusted():
    from agent.feeds import count_jobs

    assert (
        count_jobs(
            FakeHttp(sf_page(range(25), total=821)),
            {"system": "successfactors", "base": "https://x.example"},
        )
        == 821
    )
    assert (
        count_jobs(
            FakeHttp(tb_page([(1, "pune", "")])),
            {"system": "talentbrew", "base": "https://x.example"},
        )
        == 1
    )
    assert (
        count_jobs(
            FakeHttp(Response([{"uuid": "a"}, {"uuid": "b"}])),
            {"system": "rippling", "board": "x"},
        )
        == 2
    )
    assert (
        count_jobs(
            FakeHttp(TextResponse("", status=403)),
            {"system": "successfactors", "base": "https://x.example"},
        )
        == 0
    )


def test_a_lever_board_in_the_eu_region_is_read_from_the_eu_address():
    http = FakeHttp(Response([]))
    read_jobs(
        http, {"system": "lever", "board": "tomtom", "region": "eu"}, "TomTom", TODAY
    )
    assert http.calls[0][1] == "https://api.eu.lever.co/v0/postings/tomtom"


def test_eightfold_uses_the_older_interface_when_the_recipe_asks_for_it():
    recipe = {
        "system": "eightfold",
        "base": "https://jobs.acme.example",
        "domain": "acme.com",
        "api": "v2",
    }
    position = {
        "id": 7,
        "name": "Java Developer",
        "locations": ["Pune, Maharashtra, India"],
        "t_create": 1794700800,
        "canonicalPositionUrl": "https://jobs.acme.example/careers/job/7",
    }
    http = FakeHttp(Response({"count": 1, "positions": [position]}))
    [job] = read_jobs(http, recipe, "Acme", TODAY)
    assert http.calls[0][1] == "https://jobs.acme.example/api/apply/v2/jobs"
    assert http.calls[0][2]["location"] == "India"
    assert (job.id, job.posted, job.url) == (
        "eightfold:acme.com:7",
        "2026-11-15",
        "https://jobs.acme.example/careers/job/7",
    )
    assert (
        count_jobs(FakeHttp(Response({"count": 156, "positions": []})), recipe) == 156
    )


def nutanix_card(number, title, place):
    return (
        f'<p class="reference-number">{number}</p> <h2 class="card-title">'
        f'<a href="/en/jobs/{number}/some-job/" class="stretched-link">{title}</a></h2>'
        f'<div><p class="job-meta job-meta-location" lang="en-US"> {place} </p></div>'
    )


def test_nutanix_pages_are_read_until_a_short_page():
    full = TextResponse(
        "".join(
            nutanix_card(i, "Staff Engineer &amp; Lead", "Pune, India")
            for i in range(20)
        )
    )
    last = TextResponse(
        nutanix_card(99, "Member of Technical Staff 3", "Bangalore, India")
    )
    http = FakeHttp(full, last)
    jobs = read_jobs(http, {"system": "nutanix"}, "Nutanix", TODAY)
    assert len(jobs) == 21
    assert [call[2]["page"] for call in http.calls] == [1, 2]
    assert jobs[0].title == "Staff Engineer & Lead"
    assert (jobs[-1].id, jobs[-1].location, jobs[-1].url, jobs[-1].posted) == (
        "nutanix:jobs:99",
        "Bangalore, India",
        "https://careers.nutanix.com/en/jobs/99/some-job/",
        "",
    )


def test_a_nutanix_page_that_fails_is_an_error():
    with pytest.raises(FeedError, match="HTTP 403"):
        read_jobs(
            FakeHttp(TextResponse("", status=403)),
            {"system": "nutanix"},
            "Nutanix",
            TODAY,
        )


def test_google_jobs_are_read_from_the_cards_in_the_page():
    page = TextResponse(
        '<p>Google | <span><span class="r0wTof ">Bengaluru, Karnataka, India</span></span></p>'
        '<a class="x" href="jobs/results/75184274717713094-software-engineer-data?location=India&amp;q=x"'
        ' aria-label="Learn more about Software Engineer, Data &amp; AI" jsname="h"></a>'
        "<span>Hyderabad, Telangana, India</span>"
        '<a class="x" href="jobs/results/88871666280473286-staff-engineer?location=India"'
        ' aria-label="Learn more about Staff Engineer"></a>'
    )
    http = FakeHttp(page)
    first, second = read_jobs(http, {"system": "google"}, "Google", TODAY)
    assert (first.id, first.title, first.location, first.url) == (
        "google:jobs:75184274717713094",
        "Software Engineer, Data & AI",
        "Bengaluru, Karnataka, India",
        (
            "https://www.google.com/about/careers/applications/jobs/results/"
            "75184274717713094-software-engineer-data"
        ),
    )
    assert second.location == "Hyderabad, Telangana, India"
    assert http.calls[0][2]["location"] == "India"


def goldman_page(ids, total):
    items = [
        {
            "roleId": f"{i}_GS_MID_CAREER",
            "jobTitle": "Engineering-Associate-Software Engineering ",
            "locations": [
                {"primary": False, "city": "Dallas", "country": "United States"},
                {"primary": True, "city": "Bengaluru", "country": "India"},
            ],
            "externalSource": {"sourceId": str(i)},
        }
        for i in ids
    ]
    return Response({"data": {"roleSearch": {"totalCount": total, "items": items}}})


def test_goldman_roles_in_india_are_paged_through():
    http = FakeHttp(goldman_page(range(20), 23), goldman_page(range(20, 23), 23))
    jobs = read_jobs(http, {"system": "goldman"}, "Goldman Sachs", TODAY)
    assert len(jobs) == 23
    assert (jobs[0].id, jobs[0].title, jobs[0].location, jobs[0].url) == (
        "goldman:roles:0_GS_MID_CAREER",
        "Engineering-Associate-Software Engineering",
        "Bengaluru, India",
        "https://higher.gs.com/roles/0",
    )
    search = http.calls[1][2]["variables"]["searchQueryInput"]
    assert search["page"]["pageNumber"] == 1
    assert search["filters"][0]["filters"][0]["filter"] == "India"


def test_the_single_company_readers_need_no_recipe_fields():
    for system in ("nutanix", "google", "goldman"):
        assert can_read({"system": system})
