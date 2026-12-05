"""Find a company's hiring system and how to read its job feed. No model involved.

Three steps, cheapest first:
1. Look at a page (its final address and its HTML, scripts included) for the fingerprint of a
   known hiring system.
2. If none, follow the links most likely to lead to the job list, a couple of clicks deep.
3. If still none, try the company's name directly against the public feeds.

The result is a "recipe": a small dict that `agent.feeds` can read jobs with, or a note of which
unsupported system was seen, or "unknown". The HTTP client is passed in for testing.
"""

import re
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

from agent.feeds import can_read, count_jobs, read_jobs
from agent.job_filter import names_india

MAX_PAGES = 7
MAX_DEPTH = 2
LINKS_PER_PAGE = 4
MAX_CANDIDATES = 5  # feeds tested per page

_WORKDAY = re.compile(
    r"https?://([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/"
    r"(?:wday/cxs/[a-z0-9_-]+/)?(?:[a-z]{2}-[a-z]{2}/)?([a-z0-9_-]+)",
    re.IGNORECASE,
)
_NOT_A_WORKDAY_SITE = {"wday", "login", "assets", "static", "en-us"}
_GREENHOUSE = re.compile(
    r"(?:(?:job-)?boards(?:\.eu)?\.greenhouse\.io/(?:embed/job_board(?:/js)?/?\?for=)?"
    r"|boards-api\.greenhouse\.io/v1/boards/)([a-z0-9_]+)",
    re.IGNORECASE,
)
_NOT_A_GREENHOUSE_BOARD = {"embed", "v1", "boards", "js"}
_LEVER = re.compile(r"jobs\.lever\.co/([a-z0-9_-]+)", re.IGNORECASE)
_LEVER_EU = re.compile(r"jobs\.eu\.lever\.co/([a-z0-9_-]+)", re.IGNORECASE)
_ASHBY = re.compile(r"jobs\.ashbyhq\.com/([a-z0-9_.-]+)", re.IGNORECASE)
_SMARTRECRUITERS = re.compile(
    r"(?:careers|jobs)\.smartrecruiters\.com/([a-z0-9_-]+)", re.IGNORECASE
)
_ORACLE_SITE = re.compile(
    r"https?://([a-z0-9.-]+\.oraclecloud\.com)/hcmUI/CandidateExperience/[a-z-]+/sites/"
    r"([a-z0-9_-]+)",
    re.IGNORECASE,
)
_ORACLE_HOST = re.compile(
    r"([a-z0-9-]+(?:\.[a-z0-9-]+)*\.oraclecloud\.com)", re.IGNORECASE
)
# A company's own careers address in front of Oracle: careers.acme.com/en/sites/jobsearch
_SITES_PATH = re.compile(r"/sites/([a-z0-9_-]+)", re.IGNORECASE)
_EIGHTFOLD_HOST = re.compile(r"https?://([a-z0-9-]+)\.eightfold\.ai", re.IGNORECASE)
_EIGHTFOLD_DOMAIN = re.compile(
    r"domain[\"'=:\s]+([a-z0-9-]+\.(?:com|net|org|io|ai|co\.[a-z]{2}))\b", re.IGNORECASE
)
_NOT_AN_EIGHTFOLD_TENANT = {"app", "www", "static", "cdn", "assets"}


# Big companies whose own job sites give no fingerprint to find, by the first name slug.
def _workday(tenant: str, shard: str, site: str) -> dict:
    return {
        "system": "workday",
        "host": f"{tenant}.{shard}.myworkdayjobs.com",
        "tenant": tenant,
        "site": site,
    }


# Each of these was confirmed against the live feed; the company's pages do not reveal it.
KNOWN = {
    "amazon": {"system": "amazon"},
    "microsoft": {
        "system": "eightfold",
        "base": "https://apply.careers.microsoft.com",
        "domain": "microsoft.com",
    },
    "salesforce": _workday("salesforce", "wd12", "External_Career_Site"),
    "deutschebank": _workday("db", "wd3", "DBWebsite"),
    "equifax": _workday("equifax", "wd5", "External"),
    "cohesity": _workday("cohesity", "wd5", "Cohesity_Careers"),
    "vmware": _workday("broadcom", "wd1", "External_Career"),  # part of Broadcom
    "bmc": _workday("bmc", "wd1", "Bmc"),
    "morningstar": _workday("morningstar", "wd5", "Morningstar"),
    "amdocs": {
        "system": "eightfold",
        "base": "https://amdocs.eightfold.ai",
        "domain": "amdocs.com",
    },
    "autodesk": {
        "system": "eightfold",
        "base": "https://autodesk.eightfold.ai",
        "domain": "autodesk.com",
    },
    "qualcomm": {
        "system": "eightfold",
        "base": "https://qualcomm.eightfold.ai",
        "domain": "qualcomm.com",
    },
    "vodafonevois": {
        "system": "eightfold",
        "base": "https://vodafone.eightfold.ai",
        "domain": "vodafone.com",
    },
    "atlassian": {"system": "atlassian"},
    "rippling": {"system": "rippling", "board": "rippling"},
    "avaya": {"system": "successfactors", "base": "https://careers.avaya.com"},
    "nttdata": {"system": "successfactors", "base": "https://careers-inc.nttdata.com"},
    "arm": {"system": "talentbrew", "base": "https://careers.arm.com"},
    "intuit": {"system": "talentbrew", "base": "https://jobs.intuit.com"},
    "walmartglobaltech": _workday("walmart", "wd504", "WalmartExternal"),
    "walmart": _workday("walmart", "wd504", "WalmartExternal"),
    "tomtom": {"system": "lever", "board": "tomtom", "region": "eu"},
    "nutanix": {"system": "nutanix"},
    "google": {"system": "google"},
    "goldmansachs": {"system": "goldman"},
    "hsbc": {
        "system": "eightfold",
        "base": "https://portal.careers.hsbc.com",
        "domain": "hsbc.com",
        "api": "v2",
    },
}
# Systems we can recognise but not read yet. Order matters: the first match is reported.
_UNSUPPORTED = [
    ("oracle", re.compile(r"oraclecloud\.com", re.IGNORECASE)),
    ("eightfold", re.compile(r"eightfold\.ai", re.IGNORECASE)),
    ("phenom", re.compile(r"phenompeople|cdn\.phenom", re.IGNORECASE)),
    ("successfactors", re.compile(r"successfactors\.|sapsf\.|jobs2web", re.IGNORECASE)),
    ("icims", re.compile(r"icims\.com", re.IGNORECASE)),
    ("taleo", re.compile(r"taleo\.net", re.IGNORECASE)),
    ("darwinbox", re.compile(r"darwinbox", re.IGNORECASE)),
    ("workable", re.compile(r"apply\.workable\.com", re.IGNORECASE)),
    ("jobvite", re.compile(r"jobvite\.com", re.IGNORECASE)),
    ("avature", re.compile(r"avature\.net", re.IGNORECASE)),
    ("talentbrew", re.compile(r"tbcdn\.talentbrew|radancy", re.IGNORECASE)),
]
_JOB_LINK = re.compile(
    r"search|opening|position|vacanc|opportunit|all[- ]?jobs|job[- ]?list|view[- ]?jobs|"
    r"\bjobs?\b|careers?|join[- ]us|work[- ]with[- ]us|explore[- ]roles|\broles\b",
    re.IGNORECASE,
)
_STRONG_JOB_LINK = re.compile(
    r"search|opening|position|all[- ]?jobs|view[- ]?jobs|job[- ]?list|explore",
    re.IGNORECASE,
)
_SKIP_LINK = re.compile(
    r"^(mailto:|tel:|javascript:|#)|\.(pdf|png|jpe?g|svg|zip)(\?|$)|"
    r"linkedin\.com|facebook\.com|twitter\.com|x\.com/|instagram\.com|youtube\.com|"
    r"glassdoor|privacy|cookie|terms|login|signin|sign-in|blog|press|investor|news",
    re.IGNORECASE,
)


def detect_all(text: str) -> list[dict]:
    """Every readable hiring-system recipe whose fingerprint is in `text`, in the order they
    should be tried, each once. A page can mention several (for example a company's main
    Workday site and its university-hiring one)."""
    found: list[dict] = []

    def add(recipe: dict) -> None:
        if recipe not in found:
            found.append(recipe)

    for match in _WORKDAY.finditer(text):
        tenant, shard, site = match.groups()
        if site.lower() not in _NOT_A_WORKDAY_SITE:
            add(
                {
                    "system": "workday",
                    "host": f"{tenant}.{shard}.myworkdayjobs.com".lower(),
                    "tenant": tenant.lower(),
                    "site": site,
                }
            )
    for match in _GREENHOUSE.finditer(text):
        if match.group(1).lower() not in _NOT_A_GREENHOUSE_BOARD:
            add({"system": "greenhouse", "board": match.group(1).lower()})
    for system, pattern in (
        ("lever", _LEVER),
        ("ashby", _ASHBY),
        ("smartrecruiters", _SMARTRECRUITERS),
    ):
        for match in pattern.finditer(text):
            add({"system": system, "board": match.group(1)})
    for match in _LEVER_EU.finditer(text):
        add({"system": "lever", "board": match.group(1), "region": "eu"})
    for match in _ORACLE_SITE.finditer(text):
        add(
            {"system": "oracle", "host": match.group(1).lower(), "site": match.group(2)}
        )
    for match in _EIGHTFOLD_HOST.finditer(text):
        tenant = match.group(1).lower()
        if tenant in _NOT_AN_EIGHTFOLD_TENANT or "sandbox" in tenant:
            continue
        domain = _EIGHTFOLD_DOMAIN.search(text)
        add(
            {
                "system": "eightfold",
                "base": f"https://{tenant}.eightfold.ai",
                "domain": domain.group(1).lower() if domain else f"{tenant}.com",
            }
        )
    host = _ORACLE_HOST.search(text)
    site = _SITES_PATH.search(text.split("\n", 1)[0])  # the page's own address
    if host and site and not any(r["system"] == "oracle" for r in found):
        add({"system": "oracle", "host": host.group(1).lower(), "site": site.group(1)})
    return found


def detect(text: str) -> dict | None:
    """The first readable hiring-system recipe whose fingerprint is in `text`, else None."""
    candidates = detect_all(text)
    return candidates[0] if candidates else None


def best_feed(http, candidates: list[dict]) -> dict | None:
    """Of the candidate recipes, the one whose feed lists the most jobs. A feed with no jobs
    is never chosen: it is a dead or side site, not where the company posts."""
    best, size = None, 0
    for recipe in candidates[:MAX_CANDIDATES]:
        jobs = count_jobs(http, recipe)
        if jobs > size:
            best, size = recipe, jobs
    return {**best, "feed_jobs": size} if best else None


def detect_unsupported(text: str) -> str:
    """The name of a recognised but not yet readable hiring system in `text`, or ""."""
    for system, pattern in _UNSUPPORTED:
        if pattern.search(text):
            return system
    return ""


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href, self._text = dict(attrs).get("href"), []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href:
            self.links.append((self._href, " ".join("".join(self._text).split())))
            self._href = None


def job_links(html: str, page_url: str) -> list[str]:
    """Links on the page most likely to lead to the job list, best first."""
    parser = _Links()
    parser.feed(html)
    site = urlparse(page_url).netloc.removeprefix("www.")
    scored: dict[str, int] = {}
    for href, text in parser.links:
        if _SKIP_LINK.search(href):
            continue
        url = urljoin(page_url, href).split("#")[0]
        if not url.startswith("http") or url.rstrip("/") == page_url.rstrip("/"):
            continue
        label = f"{text} {href}"
        if not _JOB_LINK.search(label):
            continue
        score = 1
        if _STRONG_JOB_LINK.search(label):
            score += 2
        if detect(url) or detect_unsupported(url):
            score += 3  # points straight at a hiring system
        elif site not in urlparse(url).netloc:
            score -= 1  # some other site
        scored[url] = max(scored.get(url, 0), score)
    return sorted(scored, key=lambda url: -scored[url])[:LINKS_PER_PAGE]


def _fetch(http, url: str) -> tuple[str, str] | None:
    """(final address, HTML) of a page, or None if it cannot be read."""
    try:
        response = http.get(url)
    except Exception:  # noqa: BLE001 - any network failure just means "no page"
        return None
    if response.status_code != 200:
        return None
    return str(response.url), response.text


def crawl(http, start_url: str, pages_from=None, max_pages: int = MAX_PAGES) -> dict:
    """Look for a hiring system starting from one page, following likely links.

    `pages_from` loads the pages (default: `http`); a browser can be passed for sites built
    with JavaScript. Feeds are always tested through `http`.
    """
    loader = pages_from or http
    queue, seen, pages = [(start_url, 0)], {start_url}, 0
    unsupported, reached = "", False
    while queue and pages < max_pages:
        url, depth = queue.pop(0)
        page = _fetch(loader, url)
        pages += 1
        if page is None:
            continue
        reached = True
        final_url, html = page
        text = f"{final_url}\n{html}"
        recipe = best_feed(http, detect_all(text))
        if recipe:
            return {**recipe, "found_at": final_url}
        unsupported = unsupported or detect_unsupported(text)
        if depth < MAX_DEPTH:
            for link in job_links(html, final_url):
                if link not in seen:
                    seen.add(link)
                    queue.append((link, depth + 1))
    if unsupported:
        return {"system": unsupported, "found_at": start_url}
    return {"system": "unknown", "reached": reached}


def slugs_for(name: str) -> list[str]:
    """Likely feed names for a company: 'Palo Alto Networks' -> paloaltonetworks, palo-alto-…"""
    words = re.sub(r"\(.*?\)", " ", name.lower())
    words = re.sub(r"[^a-z0-9 ]", " ", words).split()
    words = [
        w for w in words if w not in ("inc", "ltd", "pvt", "software", "technologies")
    ]
    candidates = ["".join(words), "-".join(words), words[0] if words else ""]
    return list(dict.fromkeys(slug for slug in candidates if len(slug) >= 3))


def probe(http, name: str, today: date | None = None) -> dict | None:
    """Try the company's name against the public feeds.

    A name can belong to more than one organisation, so a guessed feed is accepted only if it
    lists at least one job in India: every company being looked for hires there.
    """
    today = today or date.today()
    for slug in slugs_for(name):
        for system in ("greenhouse", "lever", "ashby", "smartrecruiters"):
            recipe = {"system": system, "board": slug}
            try:
                jobs = read_jobs(http, recipe, name, today)
            except Exception:  # noqa: BLE001, S112 - a failed guess is just a miss
                continue
            if any(names_india(job.location) for job in jobs):
                return {**recipe, "guessed": True}
    return None


def guessed_urls(name: str) -> list[str]:
    """Obvious careers addresses for a company name, for when the sheet has none that works."""
    slugs = slugs_for(name)
    if not slugs:
        return []
    slug = slugs[0]
    return [
        f"https://www.{slug}.com/careers",
        f"https://careers.{slug}.com",
        f"https://www.{slug}.com/jobs",
        f"https://jobs.{slug}.com",
    ]


def discover(
    http, name: str, url: str = "", pages_from=None, max_pages: int = MAX_PAGES
) -> dict:
    """The best recipe for a company: from its site if possible, else from its name.

    Order: the address in the sheet, then obvious addresses built from the name (only if the
    sheet's one could not be reached at all), then the name tried against the public feeds.
    """
    slugs = slugs_for(name)
    if slugs and slugs[0] in KNOWN:
        return {**KNOWN[slugs[0]], "known": True}

    def look(address: str) -> dict:
        return crawl(http, address, pages_from, max_pages)

    found = look(url) if url.startswith("http") else {"system": "unknown"}
    if can_read(found):
        return found
    if not found.get("reached") and found["system"] == "unknown":
        for guess in guessed_urls(name):
            attempt = look(guess)
            if can_read(attempt):
                return {**attempt, "guessed": True}
            if attempt.get("reached") or attempt["system"] != "unknown":
                found = {**attempt, "start_url": guess}
                break
    guessed = probe(http, name)
    return guessed or found
