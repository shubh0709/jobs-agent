"""Sort each email into a bucket with plain rules, before any model call.

Only CANDIDATE mail goes to the model. The rules are deliberately generous towards CANDIDATE:
a wrong "candidate" costs one cheap model call, a wrong "bulk" hides a recruiter.
"""

import re
from enum import StrEnum

from agent.schemas import Email


class Bucket(StrEnum):
    SENT = "sent"  # written by the owner; used only to see who is waiting on whom
    ALERT = "alert"  # job-alert digests from portals (the volume lane)
    PORTAL_RECRUITER = "portal_recruiter"  # a recruiter's job mail sent through Naukri
    BULK = "bulk"  # newsletters, marketing, bills: ignored
    CANDIDATE = "candidate"  # may be a real hiring conversation: ask the model


# Portals whose mail is a digest or a nudge, not a conversation about one application.
ALERT_DOMAINS = (
    "naukri.com",
    "instahyre.com",
    "cutshort.io",
    "wellfound.com",
    "angel.co",
    "hirist.tech",
    "hirist.com",
    "foundit.in",
    "monsterindia.com",
    "indeed.com",
    "glassdoor.com",
    "ambitionbox.com",
    "shine.com",
    "iimjobs.com",
    "hackajob.com",
    "mail-hackajob.com",
    "talent500.co",
)
# LinkedIn sends both digests and real recruiter messages (InMail); only these are digests.
LINKEDIN_ALERT_SENDERS = (
    "jobalerts-noreply@linkedin.com",
    "jobs-noreply@linkedin.com",
    "jobs-listings@linkedin.com",
    "notifications-noreply@linkedin.com",
    "updates-noreply@linkedin.com",
    "messages-noreply@linkedin.com",
    "editors-noreply@linkedin.com",
    "linkedin@em.linkedin.com",
)
# Hiring and assessment systems. Their mail is about a specific application even when it carries
# an unsubscribe header, so it is always a candidate.
HIRING_SYSTEM_DOMAINS = (
    "myworkday.com",
    "myworkdayjobs.com",
    "workday.com",
    "greenhouse.io",
    "greenhouse-mail.io",
    "lever.co",
    "ashbyhq.com",
    "smartrecruiters.com",
    "oraclecloud.com",
    "oracle.com",
    "icims.com",
    "successfactors.com",
    "successfactors.eu",
    "taleo.net",
    "darwinbox.in",
    "darwinbox.com",
    "workable.com",
    "eightfold.ai",
    "phenompeople.com",
    "jobvite.com",
    "keka.com",
    "zohorecruit.com",
    "zohorecruit.in",
    "hirepro.in",
    "ripplehire.com",
    "doselect.email",
    "doselect.com",
    "hackerrank.com",
    "hackerearth.com",
    "codility.com",
    "codesignal.com",
    "geektrust.in",
    "geektrust.com",
    "mettl.com",
    "talview.com",
    "turbohire.co",
)
_NAUKRI_RECRUITER_SUBJECT = re.compile(r"(^|\s)Job\s*\|", re.IGNORECASE)
_JOB_WORDS = re.compile(
    r"\b(interview|recruit\w*|talent acquisition|hiring|your application|applied|application for|"
    r"job description|\bjd\b|opening|vacancy|position|resume|\bcv\b|shortlist\w*|assessment|"
    r"coding (test|round|challenge)|notice period|\bctc\b|referr\w*|candidature|candidate|"
    r"next steps?|offer letter|opportunity|role)\b",
    re.IGNORECASE,
)
# Strong enough to rescue a mail that carries an unsubscribe header.
_STRONG_SUBJECT = re.compile(
    r"\b(interview|your application|application (status|received|update)|shortlist\w*|assessment|"
    r"offer letter|thank you for (applying|your interest)|candidature)\b",
    re.IGNORECASE,
)


def _domain_matches(domain: str, known: tuple[str, ...]) -> bool:
    return any(domain == d or domain.endswith("." + d) for d in known)


def bucket_of(email: Email) -> Bucket:
    if email.is_sent:
        return Bucket.SENT
    domain, address = email.sender_domain, email.sender_address
    if _domain_matches(domain, ("naukri.com",)) and _NAUKRI_RECRUITER_SUBJECT.search(
        email.subject
    ):
        return Bucket.PORTAL_RECRUITER
    if _domain_matches(domain, ALERT_DOMAINS) or address in LINKEDIN_ALERT_SENDERS:
        return Bucket.ALERT
    if _domain_matches(domain, HIRING_SYSTEM_DOMAINS):
        return Bucket.CANDIDATE
    if email.list_unsubscribe:
        if _STRONG_SUBJECT.search(email.subject):
            return Bucket.CANDIDATE
        return Bucket.BULK
    if _JOB_WORDS.search(email.subject) or _JOB_WORDS.search(email.body_preview):
        return Bucket.CANDIDATE
    return Bucket.BULK
