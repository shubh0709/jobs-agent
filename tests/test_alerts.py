from datetime import UTC, datetime

from agent.alerts import fits_experience, leads_from, parse_linkedin, parse_naukri
from agent.schemas import Email
from agent.sheet_view import QUEUE_HEADER, queue_done_keys, sync_queue
from agent.sheets_client import SheetsClient
from tests.test_sheets import FakeSheets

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


def test_a_naukri_invite_gives_company_title_places_experience_and_salary():
    [lead] = parse_naukri(naukri())
    assert lead == {
        "id": "naukri:capgemini:python-aws-developer-lead:bengaluru",
        "source": "Naukri invite",
        "title": "Python AWS Developer/Lead",
        "company": "Capgemini",
        "location": "Bengaluru, Mumbai (All Areas)",
        "experience": "5 - 10 years",
        "salary": "10.0 lacs - 20.0 lacs",
        "link": "https://mail.google.com/mail/u/0/#all/m2",
        "received": "2026-11-14",
    }


def test_a_naukri_invite_without_a_rating_or_a_place_still_parses():
    body = "you're invited to apply to this job Tiny Startup Backend Engineer Pune 3 - 6 years Not disclosed"
    [lead] = parse_naukri(naukri(subject="✉️ Job | Backend Engineer", body=body))
    assert (lead["company"], lead["location"], lead["salary"]) == (
        "Tiny Startup",
        "",
        "Not disclosed",
    )


def test_a_naukri_subject_with_no_title_gives_nothing():
    assert parse_naukri(naukri(subject="✉️ Job |")) == []


def test_experience_ranges_are_matched_with_a_year_of_slack():
    assert fits_experience("5 - 10 years")
    assert fits_experience("3 - 4 years")
    assert fits_experience("6 - 9 years")
    assert not fits_experience("8 - 12 years")
    assert not fits_experience("0 - 2 years")
    assert fits_experience("")


def test_leads_keep_software_roles_once_and_ignore_other_portal_mail():
    senior = NAUKRI.replace("5 - 10 years", "10 - 15 years")
    emails = [
        linkedin(1, day=14),
        linkedin(3, day=12),  # the same jobs again, seen earlier
        naukri(2),
        naukri(4, subject="✉️ Job | Senior Architect in Pune", body=senior),
        mail(5, "noreply@instahyre.com", "A recruiter viewed your profile", "Hey"),
        mail(6, "newsletters-noreply@linkedin.com", "News", LINKEDIN),
    ]
    leads = leads_from(emails)
    assert sorted(leads) == [
        "linkedin:4464210068",
        "linkedin:4490756114",
        "naukri:capgemini:python-aws-developer-lead:bengaluru",
    ]
    assert leads["linkedin:4490756114"]["received"] == "2026-11-12"


def test_the_queue_tab_is_written_and_done_marks_are_read_back():
    fake = FakeSheets()
    client = SheetsClient(fake, "sheet-id")
    leads = list(leads_from([linkedin(), naukri()]).values())
    assert sync_queue(client, leads) == 3
    assert fake.tabs["Queue"][0] == QUEUE_HEADER
    assert queue_done_keys(client) == set()
    fake.tabs["Queue"][1][QUEUE_HEADER.index("Done")] = "applied"
    assert queue_done_keys(client) == {fake.tabs["Queue"][1][-1]}
    assert fake.tabs["Queue"][1][-1].startswith("lead:")


def test_an_instahyre_job_mail_gives_title_company_and_cities():
    from agent.alerts import parse_instahyre

    body = (
        "Hi Dev, Here are some new job openings. Full - Stack Developer - Java EPAM Systems "
        "Bangalore,Hyderabad,Pune Apply here EPAM Systems builds software products"
    )
    email = mail(
        1,
        "noreply@instahyre.com",
        "Job | Full - Stack Developer - Java at EPAM Systems and 1 other",
        body,
    )
    [lead] = parse_instahyre(email)
    assert (lead["title"], lead["company"], lead["location"]) == (
        "Full - Stack Developer - Java",
        "EPAM Systems",
        "Bangalore, Hyderabad, Pune",
    )
    assert lead["id"] == "instahyre:epam-systems:full-stack-developer-java"
    single = mail(
        2,
        "noreply@instahyre.com",
        "Job | Software Engineer 1 at New Relic (Bangalore)",
        "Hey",
    )
    assert parse_instahyre(single)[0]["location"] == "Bangalore"
    notice = mail(
        3,
        "noreply@instahyre.com",
        "Prathap from Scaling Theory has viewed your profile!",
        "Hey",
    )
    assert parse_instahyre(notice) == []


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


def test_a_cutshort_invite_and_its_reminder_are_one_lead():
    from agent.alerts import parse_cutshort

    [first] = parse_cutshort(
        mail(
            1,
            "neha+abc@reply.cutshort.io",
            "Full Stack Developer at A leading data firm",
            INVITE,
        )
    )
    [again] = parse_cutshort(
        mail(
            2,
            "voila@alerts.cutshort.io",
            "Missed message from A leading data firm?",
            REMINDER,
        )
    )
    assert (first["title"], first["company"], first["source"]) == (
        "Full Stack Developer",
        "A leading data firm",
        "Cutshort invite",
    )
    assert first["id"] == again["id"]


def test_a_cutshort_digest_gives_every_numbered_role_with_place_pay_and_years():
    from agent.alerts import parse_cutshort

    leads = parse_cutshort(
        mail(1, "notify@cutshort.io", "10 fresh opportunities", DIGEST)
    )
    assert [(lead["title"], lead["company"], lead["experience"]) for lead in leads] == [
        ("Software Development Engineer (Backend)", "AbleCredit", "5 - 10 years"),
        ("Senior Software Engineer (SRE)", "NeoGen Tech", "7 - 15 years"),
        ("Sales Lead", "Acme", "4 - 6 years"),
    ]
    assert leads[0]["location"] == "Bengaluru (Bangalore)"
    assert leads[1]["salary"] == "₹8-25 LPA"


def test_a_digest_line_without_a_city_or_with_extra_pay_wording_is_split_correctly():
    from agent.alerts import parse_cutshort

    text = (
        "1. Technical Lead at Protegrity | ₹15-43 LPA &nbsp;•&nbsp; 6-11 yrs Leads a team "
        "2. Java FULLSTACK at VY SYSTEMS | Mumbai &nbsp;•&nbsp; Up to ₹25 LPA &nbsp;•&nbsp; 5-10 yrs Builds apps"
    )
    first, second = parse_cutshort(mail(1, "notify@cutshort.io", "Digest", text))
    assert (first["location"], first["salary"]) == ("", "₹15-43 LPA")
    assert (second["location"], second["salary"]) == ("Mumbai", "Up to ₹25 LPA")


def test_cutshort_reminders_and_shortened_subjects_still_give_the_one_lead():
    from agent.alerts import parse_cutshort

    company = "A leading data & analytics intelligence technology solutions provider"
    full = mail(
        1,
        "neha+a@reply.cutshort.io",
        f"Full Stack Developer at {company}",
        f"Hey Dev, Neha just invited you to apply on their job, Full Stack Developer at {company} via HyrHub",
    )
    cut = mail(
        2,
        "voila@alerts.cutshort.io",
        "RE: Reminder: Full Stack Developer at A leading data & analytics intelligence ...",
        "Wanted to remind you that Neha had invited you to apply on their job, Full Stack Developer . Please reply by clicking",
    )
    missed = mail(
        3,
        "voila@alerts.cutshort.io",
        "Missed message from A leading data & analytics intelligence ...?",
        f"Neha recently showed interest in your profile for this position: Full Stack Developer at {company} via HyrHub Bengaluru",
    )
    ids = {parse_cutshort(m)[0]["id"] for m in (full, cut, missed)}
    assert ids == {"cutshort:a-leading-data-analytics:full-stack-developer"}
    assert parse_cutshort(cut)[0]["title"] == "Full Stack Developer"
    other = mail(
        4,
        "notify@cutshort.io",
        "Your profile at Cutshort",
        "Please update your profile",
    )
    assert parse_cutshort(other) == []


def test_instahyre_and_cutshort_leads_pass_through_the_same_filters():
    emails = [
        mail(
            1,
            "noreply@instahyre.com",
            "Job | Software Engineer 1 at New Relic (Bangalore)",
            "Hey",
        ),
        mail(
            2,
            "noreply@instahyre.com",
            "6 companies have recently viewed your profile",
            "Hey",
        ),
        mail(3, "notify@cutshort.io", "10 fresh opportunities", DIGEST),
        mail(
            4,
            "neha+abc@reply.cutshort.io",
            "Full Stack Developer at A leading data firm",
            INVITE,
        ),
        mail(
            5,
            "voila@alerts.cutshort.io",
            "Missed message from A leading data firm?",
            REMINDER,
        ),
    ]
    assert sorted(leads_from(emails)) == [
        "cutshort:a-leading-data-firm:full-stack-developer",
        "cutshort:ablecredit:software-development-engineer-backend",
        "instahyre:new-relic:software-engineer-1",
    ]


def test_every_job_listed_in_an_instahyre_mail_becomes_a_lead():
    from agent.alerts import parse_instahyre

    lines = [
        "Hi Dev,",
        "Your compensation will not be an issue with any of these companies.",
        "Software Engineer II",
        "Wayfair",
        "Bangalore",
        "Apply here",
        "Wayfair is the online destination for the home.",
        "Backend",
        "Spring Boot",
        "Software Engineer",
        "Cognite",
        "Bangalore,Pune",
        "Apply here",
        "Cognite is a global SaaS firm.",
        "View all 371 jobs for you",
    ]
    body = "\n".join(lines)
    email = mail(
        1,
        "noreply@instahyre.com",
        "Job | Software Engineer II at Wayfair and 1 other",
        body,
    )
    leads = parse_instahyre(email)
    assert [(lead["title"], lead["company"], lead["location"]) for lead in leads] == [
        ("Software Engineer II", "Wayfair", "Bangalore"),
        ("Software Engineer", "Cognite", "Bangalore, Pune"),
    ]
    assert leads[1]["id"] == "instahyre:cognite:software-engineer"
