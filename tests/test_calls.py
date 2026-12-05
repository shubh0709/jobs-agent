import json

import pytest

from agent.calls import new_call, normalize, who_is
from tests.test_dashboard import call, signed_in

CONTACTS = {
    "asha@acme.com": {
        "name": "Asha Rao",
        "phones": ["9876543210"],
        "companies": ["Acme", "Curatal"],
    },
    "ravi@beta.com": {"name": "Ravi", "phones": [], "companies": ["Beta"]},
}
CALLS = {
    "2026-11-10T09:00:00Z:9123456780": {
        "number": "9123456780",
        "name": "Meera",
        "company": "Gamma",
        "note": "",
        "at": "2026-11-10T09:00:00Z",
    }
}


def test_numbers_are_compared_on_their_last_ten_digits():
    assert normalize("+91 98765 43210") == normalize("098765-43210") == "9876543210"
    assert normalize("12345") == ""
    assert normalize("") == ""


def test_a_number_is_matched_to_a_recruiter_from_their_email_signature():
    assert who_is("+91 98765-43210", CONTACTS, CALLS) == [
        {
            "name": "Asha Rao",
            "company": "Acme; Curatal",
            "source": "email from asha@acme.com",
        }
    ]


def test_a_number_is_matched_to_an_earlier_logged_call():
    [match] = who_is("9123456780", CONTACTS, CALLS)
    assert (match["name"], match["company"], match["source"]) == (
        "Meera",
        "Gamma",
        "call logged 2026-11-10",
    )


def test_an_unknown_or_unusable_number_matches_nobody():
    assert who_is("9000000000", CONTACTS, CALLS) == []
    assert who_is("123", CONTACTS, CALLS) == []


def test_a_logged_call_is_cleaned_and_keyed_by_time_and_number():
    call_id, record = new_call(
        " +91 91234 56780 ",
        " Meera ",
        "Gamma",
        " call back Monday ",
        "2026-11-15T10:00:00Z",
    )
    assert call_id == "2026-11-15T10:00:00Z:9123456780"
    assert record == {
        "number": "9123456780",
        "name": "Meera",
        "company": "Gamma",
        "note": "call back Monday",
        "at": "2026-11-15T10:00:00Z",
    }
    with pytest.raises(ValueError, match="ten digits"):
        new_call("12345", "", "", "", "2026-11-15T10:00:00Z")


def test_the_dashboard_logs_a_call_and_says_who_the_number_is(dashboard_store):
    dashboard_store.put("contact", "asha@acme.com", CONTACTS["asha@acme.com"])
    body = json.dumps(
        {
            "number": "+91 98765 43210",
            "name": "",
            "company": "",
            "note": "asked for CTC",
        }
    )
    reply = call(dashboard_store, "POST", "/api/call", body, cookie=signed_in())
    assert reply["statusCode"] == 200
    assert json.loads(reply["body"])["known"][0]["name"] == "Asha Rao"
    [saved] = dashboard_store.list("call")
    assert (saved["number"], saved["note"]) == ("9876543210", "asked for CTC")

    listed = json.loads(
        call(dashboard_store, "GET", "/api/calls", cookie=signed_in())["body"]
    )["calls"]
    assert listed[0]["number"] == "9876543210"
    assert listed[0]["known"][0]["company"] == "Acme; Curatal"


def test_the_dashboard_refuses_a_bad_number_and_any_call_request_without_a_session(
    dashboard_store,
):
    bad = call(
        dashboard_store, "POST", "/api/call", '{"number": "123"}', cookie=signed_in()
    )
    assert bad["statusCode"] == 400
    for method, path in [
        ("POST", "/api/call"),
        ("GET", "/api/calls"),
        ("GET", "/api/lookup"),
    ]:
        assert (
            call(dashboard_store, method, path, '{"number": "9876543210"}')[
                "statusCode"
            ]
            == 401
        )
    assert dashboard_store.list("call") == []
