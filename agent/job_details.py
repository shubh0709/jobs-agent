"""Fetch the full description of one job, for comparing it with the owner's resume.

Each hiring system serves descriptions its own way; anything unrecognised, or a failed lookup,
falls back to reading the job's web page as text. The result is plain text, trimmed.
"""

import html
import re
from typing import Any

MAX_CHARS = 9000
MIN_USEFUL_CHARS = (
    400  # shorter than this is a shell page or an error, not a description
)
_BLOCKS = re.compile(
    r"<(script|style|noscript|svg)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL
)
_TAGS = re.compile(r"<[^>]+>")


def to_text(markup: str) -> str:
    """Readable text from HTML (which some feeds also escape once more)."""
    markup = html.unescape(markup or "")
    return " ".join(html.unescape(_TAGS.sub(" ", _BLOCKS.sub(" ", markup))).split())


def _workday(http, role: dict[str, Any]) -> str:
    host = role["url"].split("/")[2]
    tenant_site = role["id"].split(":")[1]  # "<tenant>/<site>"
    path = role["url"].split(f"/{tenant_site.split('/', 1)[1]}", 1)[1]
    data = http.get(f"https://{host}/wday/cxs/{tenant_site}{path}").json()
    return to_text(data["jobPostingInfo"]["jobDescription"])


def _greenhouse(http, role: dict[str, Any]) -> str:
    _, board, job_id = role["id"].split(":", 2)
    data = http.get(
        f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}"
    ).json()
    return to_text(data["content"])


def _lever(http, role: dict[str, Any]) -> str:
    _, board, job_id = role["id"].split(":", 2)
    data = http.get(f"https://api.lever.co/v0/postings/{board}/{job_id}").json()
    lists = " ".join(
        f"{part.get('text', '')}: {part.get('content', '')}"
        for part in data.get("lists", [])
    )
    return to_text(
        f"{data.get('descriptionPlain', '')} {lists} {data.get('additionalPlain', '')}"
    )


def _ashby(http, role: dict[str, Any]) -> str:
    _, board, job_id = role["id"].split(":", 2)
    jobs = http.get(f"https://api.ashbyhq.com/posting-api/job-board/{board}").json()[
        "jobs"
    ]
    return to_text(
        next(job.get("descriptionPlain", "") for job in jobs if job["id"] == job_id)
    )


def _smartrecruiters(http, role: dict[str, Any]) -> str:
    _, board, job_id = role["id"].split(":", 2)
    data = http.get(
        f"https://api.smartrecruiters.com/v1/companies/{board}/postings/{job_id}"
    ).json()
    sections = data.get("jobAd", {}).get("sections", {})
    return to_text(" ".join(part.get("text", "") for part in sections.values()))


def _oracle(http, role: dict[str, Any]) -> str:
    host = role["url"].split("/")[2]
    site = role["url"].split("/sites/")[1].split("/")[0]
    job_id = role["id"].rsplit(":", 1)[1]
    params = {
        "expand": "all",
        "onlyData": "true",
        "finder": f'ById;Id="{job_id}",siteNumber={site}',
    }
    endpoint = (
        f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
    )
    item = http.get(endpoint, params=params).json()["items"][0]
    fields = (
        "ExternalDescriptionStr",
        "ExternalResponsibilitiesStr",
        "ExternalQualificationsStr",
    )
    return to_text(" ".join(str(item.get(field) or "") for field in fields))


_BY_SYSTEM = {
    "workday": _workday,
    "greenhouse": _greenhouse,
    "lever": _lever,
    "ashby": _ashby,
    "smartrecruiters": _smartrecruiters,
    "oracle": _oracle,
}


def describe(http, role: dict[str, Any]) -> str:
    """The job's description as text, or "" when nothing useful could be read.

    `role` is a stored role record with its `id` included.
    """
    reader = _BY_SYSTEM.get(role.get("system", ""))
    if reader:
        try:
            text = reader(http, role)
            if len(text) >= MIN_USEFUL_CHARS:
                return text[:MAX_CHARS]
        except Exception:  # noqa: BLE001, S110 - fall back to reading the page
            pass
    try:
        text = to_text(http.get(role["url"]).text)
    except Exception:  # noqa: BLE001 - an unreadable page means no description
        return ""
    return text[:MAX_CHARS] if len(text) >= MIN_USEFUL_CHARS else ""
