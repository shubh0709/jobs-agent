"""Read open jobs from the public job feeds of common hiring systems. No model involved.

Each reader takes a "recipe" (which system, and that system's identifiers for one company) and
returns the same simple `Job` records. The HTTP client is passed in, so tests use a fake and
never touch the network. Readers return every job the feed lists; filtering by role and
location happens afterwards in `job_filter`.
"""

import html
import re
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from pydantic import BaseModel

MAX_PAGES = 15  # a safety stop for paginated feeds


class FeedError(RuntimeError):
    """The feed did not answer as expected (moved, blocked, or the recipe is wrong)."""


class Job(BaseModel):
    id: str  # unique across systems and companies: "<system>:<board>:<native id>"
    company: str
    title: str
    location: str = ""
    url: str = ""
    posted: str = ""  # ISO date, or "" when the feed does not say
    system: str = ""


def _json(response, what: str) -> Any:
    if response.status_code != 200:
        raise FeedError(f"{what} answered HTTP {response.status_code}")
    try:
        return response.json()
    except ValueError:
        raise FeedError(f"{what} did not return JSON") from None


def _day(value: str | None) -> str:
    """The date part of an ISO timestamp, or "" if it is not one."""
    text = (value or "")[:10]
    return text if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) else ""


def read_greenhouse(http, recipe: dict, company: str, today: date) -> list[Job]:
    board = recipe["board"]
    data = _json(
        http.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs"),
        f"Greenhouse board {board}",
    )
    return [
        Job(
            id=f"greenhouse:{board}:{job['id']}",
            company=company,
            title=job.get("title", "").strip(),
            location=(job.get("location") or {}).get("name", ""),
            url=job.get("absolute_url", ""),
            posted=_day(job.get("first_published") or job.get("updated_at")),
            system="greenhouse",
        )
        for job in data.get("jobs", [])
    ]


def read_lever(http, recipe: dict, company: str, today: date) -> list[Job]:
    board = recipe["board"]
    host = "api.eu.lever.co" if recipe.get("region") == "eu" else "api.lever.co"
    data = _json(
        http.get(f"https://{host}/v0/postings/{board}", params={"mode": "json"}),
        f"Lever board {board}",
    )
    jobs = []
    for job in data:
        categories = job.get("categories") or {}
        places = categories.get("allLocations") or [categories.get("location", "")]
        created = job.get("createdAt")
        posted = (
            datetime.fromtimestamp(created / 1000, tz=UTC).date().isoformat()
            if created
            else ""
        )
        jobs.append(
            Job(
                id=f"lever:{board}:{job['id']}",
                company=company,
                title=job.get("text", "").strip(),
                location="; ".join(place for place in places if place),
                url=job.get("hostedUrl", ""),
                posted=posted,
                system="lever",
            )
        )
    return jobs


def read_ashby(http, recipe: dict, company: str, today: date) -> list[Job]:
    board = recipe["board"]
    data = _json(
        http.get(f"https://api.ashbyhq.com/posting-api/job-board/{board}"),
        f"Ashby board {board}",
    )
    jobs = []
    for job in data.get("jobs", []):
        if job.get("isListed") is False:
            continue
        places = [job.get("location", "")]
        places += [p.get("location", "") for p in job.get("secondaryLocations") or []]
        jobs.append(
            Job(
                id=f"ashby:{board}:{job['id']}",
                company=company,
                title=job.get("title", "").strip(),
                location="; ".join(place for place in places if place),
                url=job.get("jobUrl", ""),
                posted=_day(job.get("publishedAt")),
                system="ashby",
            )
        )
    return jobs


def read_smartrecruiters(http, recipe: dict, company: str, today: date) -> list[Job]:
    """India postings only: the feed can filter by country, and some boards are very large."""
    board = recipe["board"]
    jobs: list[Job] = []
    for page in range(MAX_PAGES):
        data = _json(
            http.get(
                f"https://api.smartrecruiters.com/v1/companies/{board}/postings",
                params={"country": "in", "limit": 100, "offset": page * 100},
            ),
            f"SmartRecruiters board {board}",
        )
        content = data.get("content", [])
        for job in content:
            place = job.get("location") or {}
            parts = [place.get("city", "").title(), place.get("country", "").upper()]
            if place.get("remote"):
                parts.append("Remote")
            jobs.append(
                Job(
                    id=f"smartrecruiters:{board}:{job['id']}",
                    company=company,
                    title=job.get("name", "").strip(),
                    location=", ".join(part for part in parts if part),
                    url=f"https://jobs.smartrecruiters.com/{board}/{job['id']}",
                    posted=_day(job.get("releasedDate")),
                    system="smartrecruiters",
                )
            )
        if len(jobs) >= data.get("totalFound", 0) or not content:
            break
    return jobs


_WORKDAY_AGO = re.compile(r"posted\s+(\d+)\+?\s+days?\s+ago", re.IGNORECASE)


def workday_posted(text: str, today: date) -> str:
    """Workday says "Posted Today", "Posted Yesterday" or "Posted 12 Days Ago" ("30+" at most)."""
    lowered = (text or "").lower()
    if "today" in lowered:
        return today.isoformat()
    if "yesterday" in lowered:
        return (today - timedelta(days=1)).isoformat()
    match = _WORKDAY_AGO.search(lowered)
    return (today - timedelta(days=int(match.group(1)))).isoformat() if match else ""


_INDIA_PLACE = re.compile(
    r"\bindia\b|^ind\b|pune|bengaluru|bangalore|bangaluru|hyderabad|mumbai|chennai|"
    r"gurgaon|gurugram|noida|delhi|kolkata",
    re.IGNORECASE,
)


def _facet_values(facet: dict):
    """Every (filter name, label, id) in a Workday filter, including nested groups."""
    for value in facet.get("values", []):
        if "values" in value:
            yield from _facet_values(value)
        elif value.get("id"):
            yield (
                facet.get("facetParameter", ""),
                value.get("descriptor", ""),
                value["id"],
            )


def india_filter(facets: list[dict]) -> dict[str, list[str]]:
    """The Workday filter selection that means "in India" on this site.

    Sites differ: some have a country filter, some a region one, some only a list of offices.
    A value labelled exactly "India" is used on its own; otherwise every Indian office is.
    """
    found = [value for facet in facets for value in _facet_values(facet)]
    for name, label, value_id in found:
        if label.strip().lower() == "india":
            return {name: [value_id]}
    offices: dict[str, list[str]] = {}
    for name, label, value_id in found:
        if _INDIA_PLACE.search(label) and value_id not in offices.get(name, []):
            offices.setdefault(name, []).append(value_id)
    # Offices can appear under several filter names; one name is enough and avoids combining.
    return dict(sorted(offices.items(), key=lambda item: -len(item[1]))[:1])


def read_workday(http, recipe: dict, company: str, today: date) -> list[Job]:
    """The newest jobs in India, using the site's own location filter.

    Workday boards hold thousands of jobs worldwide, so this asks the site which filters it has,
    applies the India one, and pages through the result (newest first, up to a cap). A site with
    no usable location filter falls back to searching for the word "India".
    """
    host, tenant, site = recipe["host"], recipe["tenant"], recipe["site"]
    endpoint = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
    what = f"Workday site {tenant}/{site}"

    def page_of(offset: int, facets: dict, text: str) -> dict:
        body = {
            "appliedFacets": facets,
            "limit": 20,
            "offset": offset,
            "searchText": text,
        }
        return _json(http.post(endpoint, json=body), what)

    chosen = india_filter(page_of(0, {}, "").get("facets", []))
    text = "" if chosen else "India"
    jobs: dict[str, Job] = {}
    total = 0
    for page in range(MAX_PAGES):
        data = page_of(page * 20, chosen, text)
        total = total or data.get("total", 0)  # only the first page reports the total
        postings = data.get("jobPostings", [])
        for job in postings:
            path = job.get("externalPath", "")
            if not path:
                continue
            native = (job.get("bulletFields") or [path.rsplit("/", 1)[-1]])[0]
            place = job.get("locationsText", "")
            if chosen and not _INDIA_PLACE.search(place):
                place = (
                    f"{place} (India)".strip()
                )  # e.g. "3 Locations": the filter says India
            jobs[path] = Job(
                id=f"workday:{tenant}/{site}:{native}",
                company=company,
                title=job.get("title", "").strip(),
                location=place,
                url=f"https://{host}/{site}{path}",
                posted=workday_posted(job.get("postedOn", ""), today),
                system="workday",
            )
        if len(postings) < 20 or (page + 1) * 20 >= total:
            break
    return list(jobs.values())


ORACLE_PAGE = 100
ORACLE_MAX_PAGES = 5


def read_oracle(http, recipe: dict, company: str, today: date) -> list[Job]:
    """The newest jobs in India from an Oracle Recruiting site.

    The feed lists its locations with ids when asked for everything; the id of "India" is then
    applied as a filter. A site with no such location is read unfiltered and narrowed by each
    job's country code.
    """
    host, site = recipe["host"], recipe["site"]
    endpoint = f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
    what = f"Oracle site {host}/{site}"

    def ask(limit: int, offset: int, expand: str, extra: str = "") -> dict:
        finder = (
            f"findReqs;siteNumber={site},facetsList=LOCATIONS,limit={limit},"
            f"offset={offset},sortBy=POSTING_DATES_DESC{extra}"
        )
        params = {"onlyData": "true", "expand": expand, "finder": finder}
        items = _json(http.get(endpoint, params=params), what).get("items", [])
        if not items:
            raise FeedError(f"{what} returned no result set")
        return items[0]

    places = ask(1, 0, "all").get("locationsFacet") or []
    india = next(
        (p["Id"] for p in places if str(p.get("Name", "")).lower() == "india"), None
    )
    extra = f",selectedLocationsFacet={india}" if india else ""

    jobs: dict[str, Job] = {}
    for page in range(ORACLE_MAX_PAGES):
        data = ask(
            ORACLE_PAGE, page * ORACLE_PAGE, "requisitionList.secondaryLocations", extra
        )
        listed = data.get("requisitionList", [])
        for job in listed:
            if not india and job.get("PrimaryLocationCountry") != "IN":
                continue
            others = [s.get("Name", "") for s in job.get("secondaryLocations") or []]
            places_text = "; ".join(
                p for p in [job.get("PrimaryLocation", ""), *others] if p
            )
            jobs[str(job["Id"])] = Job(
                id=f"oracle:{host.split('.')[0]}/{site}:{job['Id']}",
                company=company,
                title=job.get("Title", "").strip(),
                location=places_text,
                url=f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{job['Id']}",
                posted=_day(job.get("PostedDate")),
                system="oracle",
            )
        if len(listed) < ORACLE_PAGE or (page + 1) * ORACLE_PAGE >= data.get(
            "TotalJobsCount", 0
        ):
            break
    return list(jobs.values())


EIGHTFOLD_MAX_PAGES = 10  # ten jobs a page
EIGHTFOLD_PAUSE_SECONDS = 0.5  # the site rate-limits rapid paging


def _eightfold_page(http, recipe: dict, start: int) -> tuple[list[dict], int]:
    """One page of ten positions and the total. Sites differ in which interface they allow:
    the recipe says "v2" for those where the newer one is switched off."""
    base, domain = recipe["base"].rstrip("/"), recipe["domain"]
    what = f"Eightfold site {domain}"
    if recipe.get("api") == "v2":
        params = {
            "domain": domain,
            "location": "India",
            "start": start,
            "num": 10,
            "sort_by": "timestamp",
        }
        data = _json(http.get(f"{base}/api/apply/v2/jobs", params=params), what)
        return data.get("positions", []), int(data.get("count", 0))
    params = {
        "domain": domain,
        "query": "",
        "location": "India",
        "start": start,
        "sort_by": "timestamp",
    }
    data = (
        _json(http.get(f"{base}/api/pcsx/search", params=params), what).get("data")
        or {}
    )
    return data.get("positions", []), int(data.get("count", 0))


def read_eightfold(
    http, recipe: dict, company: str, today: date, pause=time.sleep
) -> list[Job]:
    """The newest jobs in India from an Eightfold careers site (Microsoft's among them)."""
    base, domain = recipe["base"].rstrip("/"), recipe["domain"]
    jobs: dict[str, Job] = {}
    for page in range(EIGHTFOLD_MAX_PAGES):
        try:
            positions, count = _eightfold_page(http, recipe, page * 10)
        except FeedError:
            if page == 0:
                raise
            break  # rate-limited part way: keep the newest pages already read
        for job in positions:
            posted_at = (
                job.get("postedTs") or job.get("t_create") or job.get("creationTs")
            )
            link = (
                job.get("canonicalPositionUrl") or f"{base}{job.get('positionUrl', '')}"
            )
            jobs[str(job["id"])] = Job(
                id=f"eightfold:{domain}:{job['id']}",
                company=company,
                title=job.get("name", "").strip(),
                location="; ".join(job.get("locations") or []),
                url=link,
                posted=(
                    datetime.fromtimestamp(posted_at, tz=UTC).date().isoformat()
                    if posted_at
                    else ""
                ),
                system="eightfold",
            )
        if len(positions) < 10 or (page + 1) * 10 >= count:
            break
        pause(EIGHTFOLD_PAUSE_SECONDS)
    return list(jobs.values())


AMAZON_PAGE = 100
AMAZON_MAX_PAGES = 5


def _amazon_day(text: str) -> str:
    try:
        return datetime.strptime(text, "%B %d, %Y").date().isoformat()
    except (TypeError, ValueError):
        return ""


def read_amazon(http, recipe: dict, company: str, today: date) -> list[Job]:
    """The newest jobs in India from amazon.jobs, which has its own search feed."""
    jobs: dict[str, Job] = {}
    for page in range(AMAZON_MAX_PAGES):
        params = {
            "normalized_country_code[]": "IND",
            "result_limit": AMAZON_PAGE,
            "offset": page * AMAZON_PAGE,
            "sort": "recent",
        }
        data = _json(
            http.get("https://www.amazon.jobs/en/search.json", params=params),
            "amazon.jobs",
        )
        listed = data.get("jobs", [])
        for job in listed:
            native = str(job.get("id_icims") or job.get("id"))
            jobs[native] = Job(
                id=f"amazon:jobs:{native}",
                company=company,
                title=job.get("title", "").strip(),
                location=job.get("normalized_location") or job.get("location", ""),
                url=f"https://www.amazon.jobs{job.get('job_path', '')}",
                posted=_amazon_day(job.get("posted_date")),
                system="amazon",
            )
        if len(listed) < AMAZON_PAGE or (page + 1) * AMAZON_PAGE >= data.get("hits", 0):
            break
    return list(jobs.values())


def read_atlassian(http, recipe: dict, company: str, today: date) -> list[Job]:
    """Atlassian publishes its whole job list as one feed."""
    data = _json(
        http.get("https://www.atlassian.com/endpoint/careers/listings"), "Atlassian"
    )
    jobs = []
    for job in data:
        post = job.get("portalJobPost") or {}
        jobs.append(
            Job(
                id=f"atlassian:jobs:{job['id']}",
                company=company,
                title=job.get("title", "").strip(),
                location="; ".join(job.get("locations") or []),
                url=post.get("portalUrl") or job.get("applyUrl", ""),
                posted=_day(post.get("updatedDate")),
                system="atlassian",
            )
        )
    return jobs


def read_rippling(http, recipe: dict, company: str, today: date) -> list[Job]:
    """A job board on Rippling's hiring system. It gives no posting dates."""
    board = recipe["board"]
    url = f"https://api.rippling.com/platform/api/ats/v1/board/{board}/jobs"
    return [
        Job(
            id=f"rippling:{board}:{job['uuid']}",
            company=company,
            title=job.get("name", "").strip(),
            location=(job.get("workLocation") or {}).get("label", ""),
            url=job.get("url", ""),
            system="rippling",
        )
        for job in _json(http.get(url), f"Rippling board {board}")
    ]


SUCCESSFACTORS_MAX_PAGES = 8  # 25 jobs a page
_SF_ROW = re.compile(r'<tr class="data-row[^"]*">(.*?)</tr>', re.DOTALL)
_SF_LINK = re.compile(
    r'<a\b(?=[^>]*class="jobTitle-link")[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.DOTALL
)
_SF_PLACE = re.compile(r'class="jobLocation">\s*([^<]+?)\s*<')
_SF_DATE = re.compile(r'class="jobDate[^"]*">\s*([^<]+?)\s*<')
_SF_TOTAL = re.compile(r"of\s*<b>\s*([\d,]+)")


def _named_day(text: str, pattern: str) -> str:
    try:
        return datetime.strptime(text.strip(), pattern).date().isoformat()
    except (TypeError, ValueError):
        return ""


def _successfactors_page(http, base: str, start: int) -> str:
    params = {
        "q": "",
        "locationsearch": "India",
        "startrow": start,
        "sortColumn": "referencedate",
        "sortDirection": "desc",
    }
    response = http.get(f"{base}/search/", params=params)
    if response.status_code != 200:
        raise FeedError(
            f"SuccessFactors site {base} answered HTTP {response.status_code}"
        )
    return response.text


def read_successfactors(http, recipe: dict, company: str, today: date) -> list[Job]:
    """The newest jobs in India from a SuccessFactors career site, read from its search pages."""
    base = recipe["base"].rstrip("/")
    jobs: dict[str, Job] = {}
    for page in range(SUCCESSFACTORS_MAX_PAGES):
        rows = _SF_ROW.findall(_successfactors_page(http, base, page * 25))
        for row in rows:
            link = _SF_LINK.search(row)
            if not link:
                continue
            path = link.group(1)
            native = path.rstrip("/").rsplit("/", 1)[-1]
            place, when = _SF_PLACE.search(row), _SF_DATE.search(row)
            jobs[native] = Job(
                id=f"successfactors:{base.split('//')[-1]}:{native}",
                company=company,
                title=html.unescape(re.sub(r"<[^>]+>", "", link.group(2))).strip(),
                location=html.unescape(place.group(1)) if place else "",
                url=f"{base}{path}",
                posted=_named_day(when.group(1), "%b %d, %Y") if when else "",
                system="successfactors",
            )
        if len(rows) < 25:
            break
    return list(jobs.values())


TALENTBREW_MAX_PAGES = 10  # 100 jobs a page, every country
_TB_JOB = re.compile(
    r'<a\b[^>]*href="(/job/([^/"]+)/[^"]*?/(\d+))"[^>]*>(.*?)</a>', re.DOTALL
)
_TB_TITLE = re.compile(r"<h[1-4][^>]*>(.*?)</h[1-4]>", re.DOTALL)
_TB_PLACE = re.compile(r'class="[^"]*location[^"]*"[^>]*>(.*?)<', re.DOTALL)
_INDIAN_CITY_SLUGS = {
    "bengaluru", "bangalore", "pune", "hyderabad", "mumbai", "chennai", "gurgaon", "gurugram",
    "noida", "new-delhi", "delhi", "kolkata", "ahmedabad", "india",
}  # fmt: skip


def _talentbrew_page(http, base: str, page: int) -> dict:
    params = {
        "ActiveFacetID": 0,
        "CurrentPage": page,
        "RecordsPerPage": 100,
        "Keywords": "",
        "SearchResultsModuleName": "Search Results",
        "SearchFiltersModuleName": "Search Filters",
        "SortCriteria": 0,
        "SortDirection": 0,
        "SearchType": 1,
    }
    return _json(
        http.get(f"{base}/search-jobs/results", params=params), f"Job site {base}"
    )


def read_talentbrew(http, recipe: dict, company: str, today: date) -> list[Job]:
    """Jobs in India from a TalentBrew job site (ARM, Intuit). Its search cannot be narrowed to a
    country from outside, so pages of all jobs are read and the Indian cities kept: each job's
    link carries its city."""
    base = recipe["base"].rstrip("/")
    jobs: dict[str, Job] = {}
    for page in range(1, TALENTBREW_MAX_PAGES + 1):
        found = _TB_JOB.findall(_talentbrew_page(http, base, page).get("results", ""))
        for path, city, native, inner in found:
            place = _TB_PLACE.search(inner)
            location = (
                html.unescape(re.sub(r"<[^>]+>", "", place.group(1))).strip()
                if place
                else ""
            )
            if (
                city.lower() not in _INDIAN_CITY_SLUGS
                and "india" not in location.lower()
            ):
                continue
            title = _TB_TITLE.search(inner)
            text = title.group(1) if title else inner.split("<span", 1)[0]
            jobs[native] = Job(
                id=f"talentbrew:{base.split('//')[-1]}:{native}",
                company=company,
                title=html.unescape(re.sub(r"<[^>]+>", "", text)).strip(),
                location=location or f"{city.replace('-', ' ').title()}, India",
                url=f"{base}{path}",
                system="talentbrew",
            )
        if len(found) < 100:
            break
    return list(jobs.values())


_NUTANIX_CARD = re.compile(
    r'<p class="reference-number">(\d+)</p>\s*<h2 class="card-title">\s*<a href="([^"]+)"[^>]*>(.*?)</a>'
    r'.*?job-meta-location"[^>]*>\s*([^<]+?)\s*</p>',
    re.DOTALL,
)


def read_nutanix(http, recipe: dict, company: str, today: date) -> list[Job]:
    """Nutanix lists its India jobs on plain pages of twenty. No posting dates."""
    jobs: dict[str, Job] = {}
    for page in range(1, 11):
        params = {"page": page, "country": "India", "pagesize": 20}
        response = http.get("https://careers.nutanix.com/en/jobs/", params=params)
        if response.status_code != 200:
            raise FeedError(f"Nutanix answered HTTP {response.status_code}")
        cards = _NUTANIX_CARD.findall(response.text)
        for native, path, title, place in cards:
            jobs[native] = Job(
                id=f"nutanix:jobs:{native}",
                company=company,
                title=html.unescape(re.sub(r"<[^>]+>", "", title)).strip(),
                location=html.unescape(place),
                url=f"https://careers.nutanix.com{path}",
                system="nutanix",
            )
        if len(cards) < 20:
            break
    return list(jobs.values())


_GOOGLE_JOB = re.compile(
    r'href="jobs/results/(\d{10,})-([a-z0-9-]+)[^"]*"\s+aria-label="Learn more about ([^"]+)"'
)
_GOOGLE_PLACE = re.compile(r">([^<>]{3,90}, India)<")
GOOGLE_RESULTS = "https://www.google.com/about/careers/applications/jobs/results/"


def read_google(http, recipe: dict, company: str, today: date) -> list[Job]:
    """Software engineering jobs in India from Google's careers pages, which carry the list in
    the page itself. This depends on the page's wording and breaks if Google changes it."""
    jobs: dict[str, Job] = {}
    for page in range(1, 6):
        params = {"location": "India", "q": "software engineer", "page": page}
        response = http.get(GOOGLE_RESULTS, params=params)
        if response.status_code != 200:
            raise FeedError(f"Google careers answered HTTP {response.status_code}")
        text, found, last = response.text, 0, 0
        for match in _GOOGLE_JOB.finditer(text):
            native, slug, title = match.groups()
            places = _GOOGLE_PLACE.findall(text[last : match.start()])
            last, found = match.end(), found + 1
            jobs[native] = Job(
                id=f"google:jobs:{native}",
                company=company,
                title=html.unescape(title).strip(),
                location=html.unescape(places[0]) if places else "India",
                url=f"{GOOGLE_RESULTS}{native}-{slug}",
                system="google",
            )
        if found < 20:
            break
    return list(jobs.values())


GOLDMAN_API = "https://api-higher.gs.com/gateway/api/v1/graphql"
_GOLDMAN_QUERY = (
    "query GetRoles($searchQueryInput: RoleSearchQueryInput!) { roleSearch(searchQueryInput: "
    "$searchQueryInput) { totalCount items { roleId corporateTitle jobTitle locations { primary "
    "state country city } externalSource { sourceId } } } }"
)
_GOLDMAN_PLACES = [
    ("Karnataka", "Bengaluru"),
    ("Maharashtra", "Mumbai"),
    ("Telangana", "Hyderabad"),
]


def read_goldman(http, recipe: dict, company: str, today: date) -> list[Job]:
    """Goldman Sachs roles in its Indian offices, newest first, from its careers site's own
    search. No posting dates are given."""
    india = {
        "filter": "India",
        "subFilters": [
            {"filter": state, "subFilters": [{"filter": city, "subFilters": []}]}
            for state, city in _GOLDMAN_PLACES
        ],
    }
    jobs: dict[str, Job] = {}
    for page in range(10):
        search = {
            "page": {"pageSize": 20, "pageNumber": page},
            "sort": {"sortStrategy": "POSTED_DATE", "sortOrder": "DESC"},
            "filters": [{"filterCategoryType": "LOCATION", "filters": [india]}],
            "experiences": ["EARLY_CAREER", "PROFESSIONAL"],
            "searchTerm": "",
        }
        body = {
            "operationName": "GetRoles",
            "variables": {"searchQueryInput": search},
            "query": _GOLDMAN_QUERY,
        }
        found = (
            _json(http.post(GOLDMAN_API, json=body), "Goldman Sachs").get("data") or {}
        ).get("roleSearch") or {}
        items = found.get("items", [])
        for role in items:
            places = role.get("locations") or [{}]
            place = next((p for p in places if p.get("primary")), places[0])
            source = (role.get("externalSource") or {}).get("sourceId") or role[
                "roleId"
            ].split("_")[0]
            jobs[role["roleId"]] = Job(
                id=f"goldman:roles:{role['roleId']}",
                company=company,
                title=role.get("jobTitle", "").strip(),
                location=", ".join(
                    part for part in (place.get("city"), place.get("country")) if part
                ),
                url=f"https://higher.gs.com/roles/{source}",
                system="goldman",
            )
        if len(items) < 20 or (page + 1) * 20 >= found.get("totalCount", 0):
            break
    return list(jobs.values())


READERS: dict[str, Callable[..., list[Job]]] = {
    "greenhouse": read_greenhouse,
    "lever": read_lever,
    "ashby": read_ashby,
    "smartrecruiters": read_smartrecruiters,
    "workday": read_workday,
    "oracle": read_oracle,
    "eightfold": read_eightfold,
    "amazon": read_amazon,
    "atlassian": read_atlassian,
    "rippling": read_rippling,
    "successfactors": read_successfactors,
    "talentbrew": read_talentbrew,
    "nutanix": read_nutanix,
    "google": read_google,
    "goldman": read_goldman,
}


# What a recipe must contain before its feed can be read.
REQUIRED = {
    "greenhouse": ("board",),
    "lever": ("board",),
    "ashby": ("board",),
    "smartrecruiters": ("board",),
    "workday": ("host", "tenant", "site"),
    "oracle": ("host", "site"),
    "eightfold": ("base", "domain"),
    "amazon": (),
    "atlassian": (),
    "rippling": ("board",),
    "successfactors": ("base",),
    "talentbrew": ("base",),
    "nutanix": (),
    "google": (),
    "goldman": (),
}


def can_read(recipe: dict | None) -> bool:
    """True when the recipe names a system we have a reader for and is complete. Seeing that a
    company uses a system is not enough: the reader needs that company's identifiers too."""
    if not recipe or recipe.get("system") not in READERS:
        return False
    return all(recipe.get(field) for field in REQUIRED[recipe["system"]])


def count_jobs(http, recipe: dict) -> int:
    """How many jobs a feed lists in total, from one small request. 0 if it cannot be read.

    Used to test a feed before trusting it: a company's pages often mention several job sites
    (a university-hiring site, an old one), and an empty one is the wrong one.
    """
    try:
        system = recipe["system"]
        if system == "workday":
            url = f"https://{recipe['host']}/wday/cxs/{recipe['tenant']}/{recipe['site']}/jobs"
            body = {"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""}
            return int(_json(http.post(url, json=body), "Workday").get("total", 0))
        if system == "greenhouse":
            url = f"https://boards-api.greenhouse.io/v1/boards/{recipe['board']}/jobs"
            return len(_json(http.get(url), "Greenhouse").get("jobs", []))
        if system == "lever":
            host = "api.eu.lever.co" if recipe.get("region") == "eu" else "api.lever.co"
            url = f"https://{host}/v0/postings/{recipe['board']}"
            return len(_json(http.get(url, params={"mode": "json"}), "Lever"))
        if system == "ashby":
            url = f"https://api.ashbyhq.com/posting-api/job-board/{recipe['board']}"
            return len(_json(http.get(url), "Ashby").get("jobs", []))
        if system == "smartrecruiters":
            url = f"https://api.smartrecruiters.com/v1/companies/{recipe['board']}/postings"
            return int(
                _json(http.get(url, params={"limit": 1}), "SmartRecruiters").get(
                    "totalFound", 0
                )
            )
        if system == "oracle":
            url = f"https://{recipe['host']}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
            finder = f"findReqs;siteNumber={recipe['site']},limit=1,offset=0"
            items = _json(
                http.get(url, params={"onlyData": "true", "finder": finder}), "Oracle"
            ).get("items", [])
            return int(items[0].get("TotalJobsCount", 0)) if items else 0
        if system == "eightfold":
            return _eightfold_page(http, recipe, 0)[1]
        if system in ("amazon", "nutanix", "google", "goldman"):
            return 1  # one known company each, recorded after checking it by hand
        if system == "atlassian":
            return len(
                _json(
                    http.get("https://www.atlassian.com/endpoint/careers/listings"),
                    "Atlassian",
                )
            )
        if system == "rippling":
            url = f"https://api.rippling.com/platform/api/ats/v1/board/{recipe['board']}/jobs"
            return len(_json(http.get(url), "Rippling"))
        if system == "successfactors":
            page = _successfactors_page(http, recipe["base"].rstrip("/"), 0)
            total = _SF_TOTAL.search(page)
            return (
                int(total.group(1).replace(",", ""))
                if total
                else len(_SF_ROW.findall(page))
            )
        if system == "talentbrew":
            page = _talentbrew_page(http, recipe["base"].rstrip("/"), 1)
            return len(_TB_JOB.findall(page.get("results", "")))
    except Exception:  # noqa: BLE001 - any failure means "this feed is not usable"
        return 0
    return 0


def read_jobs(http, recipe: dict, company: str, today: date) -> list[Job]:
    """Every job the company's feed lists. Raises FeedError when the feed misbehaves."""
    if not can_read(recipe):
        raise FeedError(f"No reader for hiring system {recipe.get('system')!r}")
    return READERS[recipe["system"]](http, recipe, company, today)
