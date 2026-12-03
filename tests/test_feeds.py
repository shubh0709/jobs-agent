from datetime import date

import pytest

from agent.feeds import (
    Job,
    read_jobs,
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






@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr("agent.feeds.time.sleep", lambda _seconds: None)






class TextResponse:
    def __init__(self, text, status=200):
        self.text, self.status_code = text, status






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




def tb_page(jobs):
    items = "".join(
        f'<li><a href="/job/{city}/software-engineer/33099/{i}" data-job-id="{i}"><h2>Software Engineer {i}</h2>'
        f'<span class="job-location">{place}</span></a></li>'
        for i, city, place in jobs
    )
    return Response(
        {"results": f"<section><ul>{items}</ul></section>", "hasJobs": True}
    )










def nutanix_card(number, title, place):
    return (
        f'<p class="reference-number">{number}</p> <h2 class="card-title">'
        f'<a href="/en/jobs/{number}/some-job/" class="stretched-link">{title}</a></h2>'
        f'<div><p class="job-meta job-meta-location" lang="en-US"> {place} </p></div>'
    )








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




