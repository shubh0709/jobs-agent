from datetime import date

import pytest

from agent.asks import new_ask, nudges, same_person


def ask(**changes):
    record = {
        "person": "Asha Rao",
        "company": "Acme",
        "role": "Backend Engineer",
        "status": "asked",
    }
    return {
        **record,
        "on": "2026-11-10",
        "touched": "2026-11-10",
        "profile_url": "",
        **changes,
    }


def test_a_new_ask_needs_a_person_and_a_company_and_keeps_only_a_real_link():
    ask_id, record = new_ask(
        " Asha Rao ", "Acme", "SDE", "javascript:alert(1)", 123, "2026-11-10"
    )
    assert ask_id == "2026-11-10:123"
    assert (record["person"], record["status"], record["profile_url"]) == (
        "Asha Rao",
        "asked",
        "",
    )
    kept = new_ask(
        "Asha", "Acme", "", "https://www.linkedin.com/in/asha", 1, "2026-11-10"
    )[1]
    assert kept["profile_url"] == "https://www.linkedin.com/in/asha"
    with pytest.raises(ValueError, match="name and the company"):
        new_ask("", "Acme", "", "", 1, "2026-11-10")


def test_the_same_person_is_recognised_whatever_the_spacing_and_case():
    assert same_person("Asha  Rao", "ACME") == same_person("asha rao", "Acme")
    assert same_person("Asha Rao", "Acme") != same_person("Asha Rao", "Beta")


def test_a_nudge_is_suggested_once_after_three_quiet_days():
    asks = {"a": ask()}
    assert nudges(asks, set(), date(2026, 11, 12)) == []  # two days: too soon
    [action] = nudges(
        asks, set(), date(2026, 11, 13), "Hi {first_name}, about {role} at {company}?"
    )
    assert (action["type"], action["key"]) == ("Referral follow-up", "ask:a:2026-11-10")
    assert action["draft"] == "Hi Asha, about Backend Engineer at Acme?"
    assert nudges(asks, {"ask:a:2026-11-10"}, date(2026, 11, 13)) == []  # marked done
    assert nudges(asks, set(), date(2026, 12, 15)) == []  # long past: let it go


def test_no_nudge_once_the_ask_is_settled():
    for status in ("referred", "no reply", "declined"):
        assert nudges({"a": ask(status=status)}, set(), date(2026, 11, 14)) == []
    assert len(nudges({"a": ask(status="accepted")}, set(), date(2026, 11, 14))) == 1
