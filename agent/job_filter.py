"""A deliberately loose filter for jobs read from careers feeds.

The goal is to drop what is clearly not for the owner (hardware, sales, internships, director
level, jobs outside India) and keep everything else: exact titles do not matter.
"""

import re
from datetime import date, timedelta

from agent.feeds import Job

# A word that marks a software job whatever else the title says.
_SIGNAL = re.compile(
    r"software|developer|\bsde\b|backend|back[- ]end|front[- ]?end|full[- ]?stack|"
    r"\bjava\b|javascript|typescript|python|golang|\bgo\b|node\.?js|react|\.net\b|dotnet|"
    r"devops|\bsre\b|site reliability|cloud|platform|kubernetes|microservices|\bapi\b|\bweb\b|"
    r"\bai\b|\bml\b|machine learning|gen ?ai|generative|agentic|\bllm\b|data engineer|"
    r"programmer|applications? (develop|engineering)|member of technical staff|\bs?mts\b|"
    r"forward deployed|tech(nical)? lead",
    re.IGNORECASE,
)
# A plain engineer title: nothing but level words around "engineer" ("Senior Engineer II").
_PLAIN_ENGINEER = re.compile(
    r"(?:(?:senior|sr\.?|junior|jr\.?|lead|staff|associate|engineer|engineering|specialist|"
    r"technical|[ivx]{1,3}|\d|[-,/()])\s*)+",
    re.IGNORECASE,
)
_NOT_FOR_ME = re.compile(
    r"\bintern(ship)?\b|trainee|fresher|apprentice|graduate|"
    r"\b(director|vp|head of|chief|principal|distinguished|fellow)\b|"
    r"(?<!assistant )(?<!associate )\bvice president\b|"
    r"\bmanager\b|"
    r"\btest(ing)?\b|\bqa\b|quality|sdet|"
    r"sales|pre[- ]?sales|account (executive|manager)|recruit|\bhr\b|marketing|finance|legal|"
    r"support|customer success|technical writer|"
    r"hardware|embedded|firmware|vlsi|asic|fpga|rtl|verification|analog|silicon|physical design|"
    r"\bic design|circuit|memory|\bgpu\b|\bcpu\b|\brf\b|microwave|compiler|kernel|"
    r"mechanical|electrical|hvac|\bbms\b|fire|"
    r"\b(project|service|field|site|process|design|applications?|validation|datapath|controls?|"
    r"implementation|consulting|network|networking|storage)\s+engineer\b|"
    r"data analyst|business analyst|accountant|scientist|researcher",
    re.IGNORECASE,
)
_INDIA = re.compile(
    r"\bindia\b|\bind\b|\bin\b$|, in\b|pune|bengaluru|bangalore|hyderabad|mumbai|chennai|"
    r"gurugram|gurgaon|noida|delhi|kolkata|ahmedabad",
    re.IGNORECASE,
)
_PREFERRED = re.compile(r"pune|bengaluru|bangalore|remote", re.IGNORECASE)
_REMOTE = re.compile(r"remote|work from home|anywhere", re.IGNORECASE)
_ELSEWHERE = re.compile(
    r"\b(us|usa|united states|canada|uk|united kingdom|europe|emea|germany|ireland|"
    r"singapore|australia|japan|israel|poland|brazil|mexico|netherlands|france|spain)\b",
    re.IGNORECASE,
)


def is_software_role(title: str) -> bool:
    """A software signal in the title, or a plain engineer title, and nothing that rules it out."""
    if _NOT_FOR_ME.search(title):
        return False
    if _SIGNAL.search(title):
        return True
    plain = _PLAIN_ENGINEER.fullmatch(title.strip())
    return bool(plain) and "engineer" in title.lower()


def is_in_india(location: str) -> bool:
    """In India, or remote with no other country named. An empty location is kept: some feeds
    were already filtered to India and leave it blank."""
    if not location.strip() or _INDIA.search(location):
        return True
    return bool(_REMOTE.search(location)) and not _ELSEWHERE.search(location)


def names_india(location: str) -> bool:
    """The location text itself names India or an Indian city (stricter than `is_in_india`,
    which also keeps blank and plain "Remote" locations)."""
    return bool(_INDIA.search(location))


def is_preferred_city(location: str) -> bool:
    """Pune, Bengaluru or remote: the owner's first-choice locations."""
    return bool(_PREFERRED.search(location))


def is_fresh(posted: str, today: date, max_age_days: int | None) -> bool:
    """Posted within the window. A job with no known date is kept."""
    if max_age_days is None or not posted:
        return True
    return posted >= (today - timedelta(days=max_age_days)).isoformat()


def relevant(
    jobs: list[Job], today: date, max_age_days: int | None = None
) -> list[Job]:
    return [
        job
        for job in jobs
        if is_software_role(job.title)
        and is_in_india(job.location)
        and is_fresh(job.posted, today, max_age_days)
    ]
