import pytest

from agent.sheet_view import (
    PIPELINE_HEADER,
    RECRUITERS_HEADER,
    action_of,
    notes_by_key,
    pipeline_rows,
    recruiter_rows,
    sync_tabs,
)
from agent.sheets_client import SheetLayoutError, SheetsClient


class Call:
    def __init__(self, result):
        self._result = result

    def execute(self):
        return self._result


class FakeSheets:
    """An in-memory stand-in for the Google Sheets service: tab name -> rows."""

    def __init__(self, tabs=None):
        self.tabs = {
            name: [list(r) for r in rows] for name, rows in (tabs or {}).items()
        }
        self.input_options = []

    def spreadsheets(self):
        return self

    def values(self):
        return self

    @staticmethod
    def _tab(range_):
        return range_.split("!")[0].strip("'").replace("''", "'")

    def get(self, spreadsheetId, range=None, fields=None):
        if range is None:
            return Call({"sheets": [{"properties": {"title": t}} for t in self.tabs]})
        rows = self.tabs[self._tab(range)]
        return Call({"values": rows} if rows else {})

    def batchUpdate(self, spreadsheetId, body):
        for request in body["requests"]:
            self.tabs[request["addSheet"]["properties"]["title"]] = []
        return Call({})

    def clear(self, spreadsheetId, range):
        self.tabs[self._tab(range)] = []
        return Call({})

    def update(self, spreadsheetId, range, valueInputOption, body):
        self.input_options.append(valueInputOption)
        self.tabs[self._tab(range)] = [list(row) for row in body["values"]]
        return Call({})


def client(tabs=None):
    fake = FakeSheets(tabs)
    return SheetsClient(fake, "sheet-id"), fake


def app(company="Acme", **changes):
    record = {
        "company": company,
        "roles": ["Backend Engineer"],
        "via_agency": [],
        "stage": "interview",
        "waiting_on": "them",
        "reply_needed": False,
        "follow_up_due": False,
        "quiet_days": 1,
        "last_inbound_at": "2026-11-10T09:00:00+00:00",
        "last_outbound_at": "",
        "next_step": "Wait for feedback",
        "next_event_date": "",
        "contacts": ["asha@acme.com"],
        "events": [{"thread_id": "thread-1"}],
    }
    return {**record, **changes}


CONTACT = {
    "email": "asha@acme.com",
    "name": "Asha Rao",
    "phones": ["9876543210", "9123456780"],
    "companies": ["Acme", "Curatal"],
    "last_contact_at": "2026-11-10T09:00:00+00:00",
    "last_subject": "Interview",
}


def test_a_missing_tab_is_created_and_filled():
    sheets, fake = client({"Companies": [["Company Name"]]})
    sheets.replace_tab("Pipeline", ["A", "B"], [[1, 2]])
    assert fake.tabs["Pipeline"] == [["A", "B"], [1, 2]]
    assert fake.tabs["Companies"] == [["Company Name"]]


def test_a_tab_with_our_header_is_replaced_completely():
    sheets, fake = client({"Pipeline": [["A", "B"], ["old", "row"], ["older", "row"]]})
    sheets.replace_tab("Pipeline", ["A", "B"], [["new", "row"]])
    assert fake.tabs["Pipeline"] == [["A", "B"], ["new", "row"]]


def test_a_tab_with_someone_elses_header_is_never_overwritten():
    sheets, fake = client({"Pipeline": [["Company", "My own column"], ["x", "y"]]})
    with pytest.raises(SheetLayoutError, match="different header"):
        sheets.replace_tab("Pipeline", ["A", "B"], [["new", "row"]])
    assert fake.tabs["Pipeline"] == [["Company", "My own column"], ["x", "y"]]


def test_values_are_written_as_plain_text_never_as_formulas():
    sheets, fake = client()
    sheets.replace_tab("Pipeline", ["A"], [["=IMPORTXML('evil')"]])
    assert fake.input_options == ["RAW"]


def test_reading_a_missing_or_empty_tab_gives_no_rows():
    sheets, _ = client({"Empty": []})
    assert sheets.read_tab("Empty") == []
    assert sheets.read_tab("Nope") == []


def test_a_tab_name_with_an_apostrophe_is_quoted_safely():
    sheets, fake = client()
    sheets.replace_tab("Today's list", ["A"], [["x"]])
    assert fake.tabs["Today's list"] == [["A"], ["x"]]


def test_the_action_is_reply_before_follow_up():
    assert action_of(app(reply_needed=True, follow_up_due=True)) == "Reply"
    assert action_of(app(follow_up_due=True)) == "Follow up"
    assert action_of(app()) == ""


def test_a_pipeline_row_follows_the_header():
    [row] = pipeline_rows({"acme": app(next_event_date="2026-11-19")}, {"acme": "call"})
    assert dict(zip(PIPELINE_HEADER, row, strict=True)) == {
        "Action": "",
        "Company": "Acme",
        "Stage": "Interview",
        "Waiting on": "them",
        "Quiet days": 1,
        "Next date": "2026-11-19",
        "Roles": "Backend Engineer",
        "Via": "",
        "Last mail": "2026-11-10",
        "Next step": "Wait for feedback",
        "Contacts": "asha@acme.com",
        "Open in Gmail": "https://mail.google.com/mail/u/0/#all/thread-1",
        "My notes": "call",
        "Key": "acme",
    }


def test_rows_needing_action_come_first_and_rejections_last():
    rows = pipeline_rows(
        {
            "rejected": app("Rejected", stage="rejection"),
            "quiet": app("Quiet"),
            "follow": app("Follow", follow_up_due=True),
            "reply": app("Reply", reply_needed=True),
            "newer": app("Newer", last_inbound_at="2026-11-13T09:00:00+00:00"),
        },
        {},
    )
    assert [row[1] for row in rows] == ["Reply", "Follow", "Newer", "Quiet", "Rejected"]


def test_a_recruiter_row_follows_the_header():
    [row] = recruiter_rows({"asha@acme.com": CONTACT}, {})
    assert dict(zip(RECRUITERS_HEADER, row, strict=True)) == {
        "Name": "Asha Rao",
        "Email": "asha@acme.com",
        "Phones": "9876543210, 9123456780",
        "Companies": "Acme; Curatal",
        "Last contact": "2026-11-10",
        "Last subject": "Interview",
        "My notes": "",
        "Key": "asha@acme.com",
    }


def test_notes_are_read_by_key_and_only_from_a_tab_with_our_header():
    rows = [PIPELINE_HEADER, pipeline_rows({"acme": app()}, {"acme": "spoke to HR"})[0]]
    assert notes_by_key(rows, PIPELINE_HEADER) == {"acme": "spoke to HR"}
    assert notes_by_key([["Other"], ["x"]], PIPELINE_HEADER) == {}
    assert notes_by_key([], PIPELINE_HEADER) == {}


def test_a_short_row_from_the_sheet_does_not_break_reading_notes():
    assert notes_by_key([PIPELINE_HEADER, ["Reply", "Acme"]], PIPELINE_HEADER) == {}


def test_syncing_writes_both_tabs_and_keeps_notes_typed_in_the_sheet():
    sheets, fake = client()
    counts = sync_tabs(sheets, {"acme": app()}, {"asha@acme.com": CONTACT})
    assert counts == {"Pipeline": 1, "Recruiters": 1}

    notes_column = PIPELINE_HEADER.index("My notes")
    fake.tabs["Pipeline"][1][notes_column] = "referred by Ravi"
    sync_tabs(sheets, {"acme": app(stage="offer"), "beta": app("Beta")}, {})
    by_key = {row[-1]: row for row in fake.tabs["Pipeline"][1:]}
    assert by_key["acme"][notes_column] == "referred by Ravi"
    assert by_key["acme"][2] == "Offer"
    assert by_key["beta"][notes_column] == ""
    assert fake.tabs["Recruiters"] == [RECRUITERS_HEADER]
