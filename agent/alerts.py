"""Turn job-alert emails into a de-duplicated queue of leads. Plain parsing, no model.

Read: a recruiter's job invite sent through Naukri, LinkedIn's job-alert and recommendation
mails, Instahyre's matching-job mails, and Cutshort's invites and weekly digest. Everything
else from the portals (profile-view notices, newsletters, review digests) is ignored.
"""

import re
from typing import Any

from agent.job_filter import is_software_role
from agent.schemas import Email
from agent.triage import Bucket, bucket_of

OWNER_YEARS = 5
MAIL_LINK = "https://mail.google.com/mail/u/0/#all/"
_LINKEDIN_SENDERS = ("jobalerts-noreply@linkedin.com", "jobs-noreply@linkedin.com")
_LINKEDIN_JOB = re.compile(
    r"View job:\s*https?://www\.linkedin\.com/comm/jobs/view/(\d+)"
)
_RATING = re.compile(r"\s+\d(?:\.\d)?\s*\(\d+\s*Reviews?\)\s*", re.IGNORECASE)
_YEARS = re.compile(r"(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*years?", re.IGNORECASE)
_SALARY = re.compile(
    r"(\d+(?:\.\d+)?\s*(?:lacs)?\s*-\s*\d+(?:\.\d+)?\s*lacs|not disclosed)",
    re.IGNORECASE,
)
_INVITE = "to apply to this job "


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _day(email: Email) -> str:
    return email.received_at.date().isoformat() if email.received_at else ""


def parse_linkedin(email: Email) -> list[dict[str, Any]]:
    """Each job block is: title, company, location, an optional badge line, then the link."""
    leads = []
    lines = [line.strip() for line in email.body_preview.splitlines() if line.strip()]
    for index, line in enumerate(lines):
        match = _LINKEDIN_JOB.match(line)
        if not match:
            continue
        block = []
        for earlier in reversed(lines[max(0, index - 4) : index]):
            if earlier.startswith("---") or earlier.lower().startswith("http"):
                break
            block.insert(0, earlier)
        if len(block) < 3:
            continue
        title, company, location = block[0], block[1], block[2]
        job_id = match.group(1)
        leads.append(
            {
                "id": f"linkedin:{job_id}",
                "source": "LinkedIn alert",
                "title": title,
                "company": company,
                "location": location,
                "experience": "",
                "salary": "",
                "link": f"https://www.linkedin.com/jobs/view/{job_id}/",
                "received": _day(email),
            }
        )
    return leads


def parse_naukri(email: Email) -> list[dict[str, Any]]:
    """A recruiter's invite: 'Job | <title> in <places>' in the subject; company, experience
    and salary in a fixed order in the body."""
    heading = email.subject.split("|", 1)[1].strip() if "|" in email.subject else ""
    title, found, location = heading.rpartition(" in ")
    if not found:
        title, location = heading, ""
    title, location = title.strip(), location.strip(" []")
    if not title:
        return []
    body = " ".join(email.body_preview.split())
    rest = body.partition(_INVITE)[2]
    cut = rest.find(title[:25]) if rest else -1
    company = _RATING.split(rest[:cut] if cut > 0 else "")[0].strip() if cut > 0 else ""
    after = rest[cut:] if cut >= 0 else body
    years, salary = _YEARS.search(after), _SALARY.search(after)
    place = location.split(",")[0]
    return [
        {
            "id": f"naukri:{_slug(company) or 'unknown'}:{_slug(title)}:{_slug(place)}",
            "source": "Naukri invite",
            "title": title,
            "company": company,
            "location": location,
            "experience": f"{years.group(1)} - {years.group(2)} years" if years else "",
            "salary": salary.group(1) if salary else "",
            "link": MAIL_LINK + email.id,
            "received": _day(email),
        }
    ]


_AND_OTHERS = re.compile(r"\s+and \d+ others?$", re.IGNORECASE)
_PLACE_IN_BRACKETS = re.compile(r"\s*\(([^()]*)\)\s*$")


def parse_instahyre(email: Email) -> list[dict[str, Any]]:
    """'Job | <title> at <company> (<city>)' in the subject; the body repeats title and company,
    then the cities, then 'Apply here'. Each further job in the mail is three lines (title,
    company, cities) above its own 'Apply here'."""
    heading = email.subject.split("|", 1)[1].strip() if "|" in email.subject else ""
    heading = _AND_OTHERS.sub("", heading)
    title, found, company = heading.rpartition(" at ")
    if not found:
        return []
    place = _PLACE_IN_BRACKETS.search(company)
    location = place.group(1) if place else ""
    company = _PLACE_IN_BRACKETS.sub("", company).strip()
    body = " ".join(email.body_preview.split())
    listed = re.search(
        re.escape(f"{title} {company}") + r"\s+(.{2,60}?)\s+Apply here", body
    )
    if listed:
        location = listed.group(1).replace(",", ", ")
    jobs = [(title.strip(), company, location)]
    lines = [line.strip() for line in email.body_preview.splitlines() if line.strip()]
    for at, line in enumerate(lines):
        if line == "Apply here" and at >= 3:
            jobs.append(
                (lines[at - 3], lines[at - 2], lines[at - 1].replace(",", ", "))
            )
    leads: dict[str, dict[str, Any]] = {}
    for job_title, job_company, place in jobs:
        lead_id = f"instahyre:{_slug(job_company)}:{_slug(job_title)}"
        leads.setdefault(
            lead_id,
            {
                "id": lead_id,
                "source": "Instahyre",
                "title": job_title,
                "company": job_company,
                "location": place,
                "experience": "",
                "salary": "",
                "link": MAIL_LINK + email.id,
                "received": _day(email),
            },
        )
    return list(leads.values())


_CUTSHORT_PREFIX = re.compile(r"^(?:(?:re|reminder)\s*:\s*)+", re.IGNORECASE)
_CUTSHORT_POSITION = re.compile(
    r"for this position:\s*(?P<title>.+?) at (?P<company>.+?)(?=\s+via\s|$)"
)
_CUTSHORT_ITEM = re.compile(
    r"\d+\.\s+(?P<title>.+?) at (?P<company>.+?) \| (?P<rest>.*?)"
    r"(?P<low>\d+)\s*-\s*(?P<high>\d+)\s*yrs"
)


def _cutshort_lead(
    email: Email, source: str, title: str, company: str, **more
) -> dict[str, Any]:
    company = company.strip(" .\u2026")
    # A subject line shortens a long company name; the first words identify it either way.
    identity = "-".join(_slug(company).split("-")[:4])
    return {
        "id": f"cutshort:{identity}:{_slug(title)}",
        "source": source,
        "title": title.strip(),
        "company": company,
        "location": more.get("location", ""),
        "experience": more.get("experience", ""),
        "salary": more.get("salary", ""),
        "link": MAIL_LINK + email.id,
        "received": _day(email),
    }


def parse_cutshort(email: Email) -> list[dict[str, Any]]:
    """The weekly digest (numbered lines of 'title at company | place \u2022 pay \u2022 years'), or a
    recruiter's invite. An invite and its reminders all give the same lead: their subject is
    '<title> at <company>', and a 'Missed message' mail names the position in its body."""
    body = " ".join(email.body_preview.replace("&nbsp;", " ").split())
    leads = []
    for item in _CUTSHORT_ITEM.finditer(body):
        parts = [part.strip() for part in item["rest"].split("\u2022") if part.strip()]
        leads.append(
            _cutshort_lead(
                email,
                "Cutshort digest",
                item["title"],
                item["company"],
                location=next((p for p in parts if "\u20b9" not in p), ""),
                salary=next((p for p in parts if "\u20b9" in p), ""),
                experience=f"{item['low']} - {item['high']} years",
            )
        )
    if leads:
        return leads
    subject = _CUTSHORT_PREFIX.sub("", email.subject.strip())
    if "missed message" in subject.lower():
        named = _CUTSHORT_POSITION.search(body)
        return (
            [_cutshort_lead(email, "Cutshort invite", named["title"], named["company"])]
            if named
            else []
        )
    title, found, company = subject.rpartition(" at ")
    if found and "invited you to apply" in body:
        return [_cutshort_lead(email, "Cutshort invite", title, company)]
    return []


def fits_experience(experience: str, owner_years: int = OWNER_YEARS) -> bool:
    """The asked range includes the owner's years, with a year of slack. No range: kept."""
    match = _YEARS.search(experience)
    if not match:
        return True
    low, high = float(match.group(1)), float(match.group(2))
    return low <= owner_years + 1 and high >= owner_years - 1


def leads_from(emails: list[Email]) -> dict[str, dict[str, Any]]:
    """Leads by id from a batch of mail: software roles that fit the owner's experience. The
    same job seen in several mails is kept once, with its earliest date."""
    leads: dict[str, dict[str, Any]] = {}
    for email in sorted(emails, key=_day):
        bucket, sender = bucket_of(email), email.sender_address
        if bucket == Bucket.PORTAL_RECRUITER:
            found = parse_naukri(email)
        elif bucket != Bucket.ALERT:
            continue
        elif sender in _LINKEDIN_SENDERS:
            found = parse_linkedin(email)
        elif email.sender_domain.endswith("instahyre.com") and "|" in email.subject:
            found = parse_instahyre(email)
        elif email.sender_domain.endswith("cutshort.io"):
            found = parse_cutshort(email)
        else:
            continue
        for lead in found:
            if is_software_role(lead["title"]) and fits_experience(lead["experience"]):
                leads.setdefault(lead["id"], lead)
    return leads
