"""Load current application documents from the links selected on the dashboard."""

import base64
import re
from typing import Any

from googleapiclient.discovery import build

from agent.auth import DOCUMENT_SCOPES, refreshed_credentials
from agent.resume_files import parse_resume

DOC = re.compile(r"https://docs\.google\.com/document/d/([A-Za-z0-9_-]+)")
FILE = re.compile(r"https://drive\.google\.com/file/d/([A-Za-z0-9_-]+)")


def _paragraphs(elements: list[dict[str, Any]]) -> list[str]:
    lines = []
    for element in elements:
        if "paragraph" in element:
            text = "".join(item.get("textRun", {}).get("content", "")
                           for item in element["paragraph"].get("elements", []))
            if text.strip():
                lines.append(text.strip())
        for row in element.get("table", {}).get("tableRows", []):
            for cell in row.get("tableCells", []):
                lines.extend(_paragraphs(cell.get("content", [])))
    return lines


def _doc_lines(service, document_id: str) -> list[str]:
    doc = service.documents().get(documentId=document_id, includeTabsContent=True).execute()
    def tabs(items):
        for tab in items:
            yield from _paragraphs(tab.get("documentTab", {}).get("body", {}).get("content", []))
            yield from tabs(tab.get("childTabs", []))
    return list(tabs(doc.get("tabs", []))) or _paragraphs(doc.get("body", {}).get("content", []))


def answer_bank_from_text(text: str) -> dict[str, str]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    answers = {}
    for index, line in enumerate(lines[:-1]):
        if re.match(r"Q\d+\s*\|", line) and lines[index + 1].startswith("Answer:"):
            answer = lines[index + 1].removeprefix("Answer:").strip()
            if answer and not answer.lower().startswith("do you have"):
                answers[line.split("|", 1)[1].strip().rstrip("*").casefold()] = answer
    return answers


def answer_bank(env, url: str) -> dict[str, str]:
    match = DOC.match(url)
    if not match:
        return {}
    lines = _doc_lines(build("docs", "v1", credentials=refreshed_credentials(env, DOCUMENT_SCOPES),
                             cache_discovery=False), match.group(1))
    return answer_bank_from_text("\n".join(lines))


def resume_source(env, store, url: str) -> dict[str, str]:
    if not url:
        return store.get("profile", "resume") or {}
    creds = refreshed_credentials(env, DOCUMENT_SCOPES)
    doc = DOC.match(url)
    if doc:
        text = "\n".join(_doc_lines(build("docs", "v1", credentials=creds,
                                            cache_discovery=False), doc.group(1)))
        drive = build("drive", "v3", credentials=creds, cache_discovery=False)
        raw = drive.files().export_media(fileId=doc.group(1), mimeType="application/pdf").execute()
        name = "resume.pdf"
    else:
        file = FILE.match(url)
        if not file:
            raise ValueError("The resume link must point to a Google Drive file or Doc.")
        drive = build("drive", "v3", credentials=creds, cache_discovery=False)
        metadata = drive.files().get(fileId=file.group(1), fields="name,size,mimeType").execute()
        if int(metadata.get("size", 0)) > 5_000_000:
            raise ValueError("The Drive resume must be under 5 MB.")
        name = metadata["name"]
        raw = drive.files().get_media(fileId=file.group(1)).execute()
        text = ""
    encoded = base64.b64encode(raw).decode()
    parsed, suffix = parse_resume(name, encoded)
    return {"text": text or parsed, "content": encoded, "filename": name,
            "format": suffix}
