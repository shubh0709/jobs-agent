"""Read and write named tabs of the Google Sheet.

The Google `service` object is injected so tests use a fake. Values are written with RAW so text
that came from an email (a subject like `=IMPORTXML(...)`) is stored as plain text and never run
as a formula. A tab is only ever replaced when its header row is the one this code writes, so a
tab the owner made by hand can never be overwritten.
"""


class SheetLayoutError(RuntimeError):
    """The tab exists with a different header row, so nothing was written."""


def _a1(tab: str, cells: str = "") -> str:
    name = tab.replace("'", "''")
    return f"'{name}'!{cells}" if cells else f"'{name}'"


class SheetsClient:
    def __init__(self, service, spreadsheet_id: str) -> None:
        self._sheets = service.spreadsheets()
        self._values = self._sheets.values()
        self._id = spreadsheet_id

    def tab_names(self) -> list[str]:
        meta = self._sheets.get(
            spreadsheetId=self._id, fields="sheets.properties.title"
        ).execute()
        return [sheet["properties"]["title"] for sheet in meta.get("sheets", [])]

    def read_tab(self, tab: str) -> list[list[str]]:
        """Every row of the tab as text; an empty list if the tab does not exist or is empty."""
        if tab not in self.tab_names():
            return []
        rows = (
            self._values.get(spreadsheetId=self._id, range=_a1(tab))
            .execute()
            .get("values", [])
        )
        return [[str(cell) for cell in row] for row in rows]

    def replace_tab(
        self,
        tab: str,
        header: list[str],
        rows: list[list],
        earlier_headers: tuple[list[str], ...] = (),
    ) -> None:
        """Make the tab hold exactly `header` + `rows`, creating it if needed.

        `earlier_headers` are header rows this code wrote in the past: a tab still carrying one
        is ours and may be replaced, which is how a tab gains or loses a column.
        """
        if tab not in self.tab_names():
            self._sheets.batchUpdate(
                spreadsheetId=self._id,
                body={"requests": [{"addSheet": {"properties": {"title": tab}}}]},
            ).execute()
        else:
            existing = self.read_tab(tab)
            found = [cell.strip() for cell in existing[0]] if existing else []
            if found and found not in (header, *earlier_headers):
                raise SheetLayoutError(
                    f"The '{tab}' tab has a different header row, so nothing was written. "
                    f"Found: {found}. Expected: {header}."
                )
            self._values.clear(spreadsheetId=self._id, range=_a1(tab)).execute()
        self._values.update(
            spreadsheetId=self._id,
            range=_a1(tab, "A1"),
            valueInputOption="RAW",
            body={"values": [header, *rows]},
        ).execute()
