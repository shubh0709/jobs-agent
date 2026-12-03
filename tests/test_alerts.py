from datetime import UTC, datetime

from agent.alerts import parse_linkedin
from agent.schemas import Email

LINKEDIN = """Your job alert for software engineer in Bengaluru
AI and Automation Developer
HP
Bengaluru
Top applicant
View job: https://www.linkedin.com/comm/jobs/view/4490756114/?trackingId=abc&refId=x
---------------------------------------------------------
Software Engineer II
Duck Creek Technologies
Bengaluru
View job: https://www.linkedin.com/comm/jobs/view/4464210068/?trackingId=def
---------------------------------------------------------
Sales Manager
Acme
Pune
Fast growing
View job: https://www.linkedin.com/comm/jobs/view/111/?t=1
---------------------------------------------------------
See all jobs on LinkedIn:  https://www.linkedin.com/comm/jobs/search-results/?x=1
"""
NAUKRI = (
    "Job invite from recruiter. Apply now! Get app Dev Kumar, you're invited to apply to this "
    "job Capgemini 3.6 (60318 Reviews) Python AWS Developer/Lead Bengaluru, Mumbai (All Areas) "
    "5 - 10 years 10.0 lacs - 20.0 lacs Hybrid Python, Microservices Apply now Job description"
)


def mail(n, sender, subject, body, day=14):
    return Email(
        id=f"m{n}",
        thread_id=f"t{n}",
        sender=sender,
        subject=subject,
        body_preview=body,
        received_at=datetime(2026, 11, day, 9, 0, tzinfo=UTC),
    )


def linkedin(n=1, day=14):
    return mail(
        n, "LinkedIn <jobalerts-noreply@linkedin.com>", "New jobs", LINKEDIN, day
    )


def naukri(
    n=2,
    subject="✉️ Job | Python AWS Developer/Lead in Bengaluru, Mumbai (All Areas)",
    body=NAUKRI,
):
    return mail(n, "asha.raoabc=@naukri.com", subject, body)


def test_every_job_in_a_linkedin_alert_is_read_with_a_clean_link():
    leads = parse_linkedin(linkedin())
    assert [(lead["title"], lead["company"], lead["location"]) for lead in leads] == [
        ("AI and Automation Developer", "HP", "Bengaluru"),
        ("Software Engineer II", "Duck Creek Technologies", "Bengaluru"),
        ("Sales Manager", "Acme", "Pune"),
    ]
    assert leads[0]["id"] == "linkedin:4490756114"
    assert leads[0]["link"] == "https://www.linkedin.com/jobs/view/4490756114/"
    assert leads[0]["received"] == "2026-11-14"
















INVITE = (
    "Full Stack Developer at A leading data firm Hey Dev, Neha Koshy just invited you to apply on "
    "their job, Full Stack Developer at A leading data firm via HyrHub Neha Koshy , Hiring at HyrHub"
)
REMINDER = (
    "Missed message? Hey Dev Kumar, I saw that Neha Koshy from A leading data firm recently showed "
    "interest in your profile for this position: Full Stack Developer at A leading data firm via "
    "HyrHub Bengaluru"
)
DIGEST = (
    "Hi Dev, Your weekly job digest is here. TOP PICKS FOR YOU ----- "
    "1. Software Development Engineer (Backend) at AbleCredit | Bengaluru (Bangalore) &nbsp;•&nbsp; 5-10 yrs "
    "A senior backend developer who solves problems "
    "2. Senior Software Engineer (SRE) at NeoGen Tech | Gurugram &nbsp;•&nbsp; ₹8-25 LPA &nbsp;•&nbsp; 7-15 yrs "
    "A senior engineer 3. Sales Lead at Acme | Pune &nbsp;•&nbsp; 4-6 yrs Sells things"
)












