"""Read a small company spreadsheet without executing workbook content."""

import base64
import csv
import io
import re
import xml.etree.ElementTree as ET
import zipfile

MAX_BYTES = 2_000_000
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def rows_from_upload(filename: str, encoded: str) -> list[dict[str, str]]:
    raw = base64.b64decode(encoded, validate=True)
    if len(raw) > MAX_BYTES:
        raise ValueError("The spreadsheet must be under 2 MB.")
    if filename.lower().endswith(".csv"):
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
    elif filename.lower().endswith(".xlsx"):
        with zipfile.ZipFile(io.BytesIO(raw)) as workbook:
            if sum(item.file_size for item in workbook.infolist()) > 10_000_000:
                raise ValueError("The spreadsheet is too large after opening.")
            strings = []
            if "xl/sharedStrings.xml" in workbook.namelist():
                root = ET.fromstring(workbook.read("xl/sharedStrings.xml"))
                strings = ["".join(t.text or "" for t in item.findall(".//m:t", NS))
                           for item in root.findall("m:si", NS)]
            sheet = ET.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
            rows = []
            for row in sheet.findall(".//m:sheetData/m:row", NS):
                cells = {}
                for cell in row.findall("m:c", NS):
                    letters = re.match(r"[A-Z]+", cell.get("r", ""))
                    if not letters:
                        continue
                    col = 0
                    for letter in letters.group():
                        col = col * 26 + ord(letter) - 64
                    value = cell.find("m:v", NS)
                    inline = cell.find("m:is", NS)
                    text = value.text if value is not None else "".join(
                        node.text or "" for node in inline.findall(".//m:t", NS)
                    ) if inline is not None else ""
                    cells[col - 1] = strings[int(text)] if cell.get("t") == "s" and text else text
                rows.append([cells.get(i, "") for i in range(max(cells, default=-1) + 1)])
    else:
        raise ValueError("Upload a .csv or .xlsx file.")
    if not rows:
        return []
    names = [str(value).strip().lower() for value in rows[0]]
    name_col = next((i for i, name in enumerate(names) if name in
        ("company", "company name", "name")), None)
    if name_col is None:
        raise ValueError("The first row needs a Company or Company Name column.")
    columns = {name: i for i, name in enumerate(names)}
    def value(row, *keys):
        return next((str(row[columns[key]]).strip() for key in keys
                     if key in columns and columns[key] < len(row)), "")
    return [{"name": value(row, "company", "company name", "name"),
             "tier": value(row, "tier") or "B",
             "careers_url": value(row, "careers url", "careers page url", "url")}
            for row in rows[1:] if name_col < len(row) and str(row[name_col]).strip()]
