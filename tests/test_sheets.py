import pytest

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






def test_a_tab_with_someone_elses_header_is_never_overwritten():
    sheets, fake = client({"Pipeline": [["Company", "My own column"], ["x", "y"]]})
    with pytest.raises(SheetLayoutError, match="different header"):
        sheets.replace_tab("Pipeline", ["A", "B"], [["new", "row"]])
    assert fake.tabs["Pipeline"] == [["Company", "My own column"], ["x", "y"]]




















