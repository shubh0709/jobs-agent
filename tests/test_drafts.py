from pathlib import Path

import pytest
from pydantic import ValidationError

from agent.drafts import add_drafts, draft_for, fill, first_name, linkedin_links
from agent.profile import Profile, load_profile, load_templates
from agent.sheet_view import TODAY_EARLIER_HEADERS, TODAY_HEADER, done_keys, sync_today
from agent.sheets_client import SheetsClient
from tests.test_sheets import FakeSheets

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = load_templates(ROOT / "templates.toml")
ME = Profile(
    name="Dev Kumar",
    phone="9000000001",
    resume_url="https://example.com/cv",
    years_experience="5+",
    pitch="backend work in Java",
    notice="can join from 8 December",
    location="Pune",
    college="Example Institute",
)


def action(kind, **more):
    base = {
        "key": "k",
        "type": kind,
        "company": "Acme",
        "what": "Backend Engineer; Other Role",
        "why": "",
        "contact": "asha@acme.com",
        "link": "https://acme.example/job/1",
    }
    return {**base, **more}


def test_first_names_come_from_the_usual_name_shapes():
    assert first_name("Asha Rao") == "Asha"
    assert first_name("Amjad, Mohammad") == "Mohammad"
    assert first_name("aditya shrivasta, gaurav patil") == "Gaurav"
    assert first_name("via Sagar Y") == "Sagar"
    assert first_name("noreply@acme.com") == "there"
    assert first_name("") == "there"


def test_lines_whose_value_is_empty_are_dropped():
    text = fill(
        "Hi {first_name},\n- Notice: {notice}\n- CTC: {expected_ctc}\nBye",
        {"first_name": "Asha", "notice": "30 days", "expected_ctc": ""},
    )
    assert text == "Hi Asha,\n- Notice: 30 days\nBye"


def test_a_referral_ask_names_the_person_role_and_link():
    text = draft_for(
        action("Ask referral", contact="Ravi Shah"), ME, TEMPLATES, "Ravi Shah"
    )
    assert text.startswith("Hi Ravi,")
    assert "Acme: Backend Engineer" in text
    assert "https://acme.example/job/1" in text
    assert "backend work in Java" in text
    assert "{" not in text


def test_a_connection_note_always_fits_linkedins_limit():
    long_role = (
        "Senior Staff Software Engineer, Distributed Systems and Platform Reliability "
        * 3
    )
    text = draft_for(action("Find referrer", what=long_role), ME, TEMPLATES)
    assert len(text) <= 300
    assert "Acme" in text and "Dev Kumar" in text


def test_a_follow_up_and_an_outreach_reply_use_their_templates():
    follow = draft_for(action("Follow up"), ME, TEMPLATES, "Asha Rao")
    assert "follow up on the Backend Engineer role at Acme" in follow
    assert follow.endswith("Dev Kumar\n9000000001")
    reply = draft_for(action("Reply", stage="outreach"), ME, TEMPLATES, "Asha Rao")
    assert "Notice period: can join from 8 December" in reply
    assert "Expected CTC" not in reply  # empty in the profile, so the line is dropped


def test_replies_to_specific_questions_and_tasks_get_no_draft():
    assert draft_for(action("Reply", stage="interview"), ME, TEMPLATES) == ""
    assert draft_for(action("Complete task"), ME, TEMPLATES) == ""
    assert draft_for(action("Prepare"), ME, TEMPLATES) == ""


def test_linkedin_links_are_plain_search_addresses_warmest_first():
    links = linkedin_links(
        "Acme Corp", "Example Institute", ["Globex", " "]
    ).splitlines()
    assert [line.split(":")[0] for line in links] == [
        "Already connected",
        "Ex-Globex",
        "Alumni",
        "Engineers there",
        "2nd-degree",
        "Hiring posts",
    ]
    assert all("https://www.linkedin.com/search/results/" in line for line in links)
    assert (
        "keywords=%22Acme%20Corp%22" in links[0] and "network=%5B%22F%22%5D" in links[0]
    )
    assert "%22Globex%22" in links[1]
    assert "geoUrn=" in links[3] and "network=%5B%22S%22%5D" in links[4]
    assert "past-week" in links[5]
    assert len(linkedin_links("Acme").splitlines()) == 4


def test_drafts_use_the_contacts_name_and_only_roles_get_people_links():
    actions = [action("Follow up"), action("Find referrer", contact="")]
    out = add_drafts(actions, ME, TEMPLATES, {"asha@acme.com": "Asha Rao"})
    assert out[0]["draft"].startswith("Hi Asha,")
    assert out[0]["find_people"] == ""
    assert "2nd-degree" in out[1]["find_people"]


def test_the_profile_refuses_a_misspelt_key(tmp_path):
    (tmp_path / "profile.toml").write_text('name = "Dev"\nnotise = "x"\n')
    with pytest.raises(ValidationError):
        load_profile(tmp_path / "profile.toml")
    assert load_profile(ROOT / "profile.example.toml").name == "Your Name"


def test_a_today_tab_with_the_earlier_header_is_upgraded_and_its_done_marks_kept():
    old = TODAY_EARLIER_HEADERS[0]
    fake = FakeSheets(
        {"Today": [old, [1, "Reply", "Acme", "", "", "", "", "x", "reply:a"]]}
    )
    client = SheetsClient(fake, "sheet-id")
    assert done_keys(client) == {"reply:a"}
    sync_today(
        client, add_drafts([{**action("Follow up"), "priority": 1}], ME, TEMPLATES, {})
    )
    assert fake.tabs["Today"][0] == TODAY_HEADER
    assert fake.tabs["Today"][1][TODAY_HEADER.index("Draft")].startswith("Hi")


def test_a_sentence_ending_in_a_colon_is_kept():
    reply = draft_for(action("Reply", stage="outreach"), ME, TEMPLATES, "Asha Rao")
    assert "Thanks for reaching out about the Backend Engineer role at Acme." in reply
    assert "My details:" in reply


def test_a_stranger_gets_a_second_fuller_message_for_after_they_accept():
    templates = {
        "connection_note": "Hi, interested in {role} at {company}. {me}",
        "referral_after_accept": "Thanks for connecting! {role} at {company}\n{link}\nResume: {resume_url}",
    }
    role = {
        "type": "Find referrer",
        "company": "Acme",
        "what": "Backend Engineer",
        "link": "https://acme.example/job",
    }
    reply = {"type": "Reply", "company": "Beta", "what": "SDE", "stage": "interview"}
    stranger, other = add_drafts([role, reply], ME, templates, {})
    assert stranger["draft_after"].startswith(
        "Thanks for connecting! Backend Engineer at Acme"
    )
    assert "https://acme.example/job" in stranger["draft_after"]
    assert other["draft_after"] == ""
