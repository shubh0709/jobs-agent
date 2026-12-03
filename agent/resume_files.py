"""Read a user-uploaded resume and keep the original bytes for application uploads."""

import base64
import io
import re
import xml.etree.ElementTree as ET
import zipfile

MAX_BYTES = 5_000_000


def latex_to_text(source: str) -> str:
    """Extract readable resume content from an older stored LaTeX source record."""
    if "\\begin{document}" in source:
        source = source.split("\\begin{document}", 1)[1]
        source = source.split("\\end{document}", 1)[0]
    text = re.sub(r"%[^\n]*", "", source)
    text = re.sub(r"\\[A-Za-z@]+(?:\[[^]]*\])?", " ", text)
    text = re.sub(r"[{}\\]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def parse_resume(filename: str, encoded: str) -> tuple[str, str]:
    raw = base64.b64decode(encoded, validate=True)
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError("The resume must be between 1 byte and 5 MB.")
    suffix = filename.lower().rsplit(".", 1)[-1]
    if suffix == "txt":
        text = raw.decode("utf-8-sig")
    elif suffix == "pdf":
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError

        try:
            text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(raw)).pages)
        except PdfReadError as error:
            raise ValueError("Could not read this PDF resume.") from error
    elif suffix == "docx":
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            root = ET.fromstring(archive.read("word/document.xml"))
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        text = "\n".join("".join(node.text or "" for node in p.findall(".//w:t", ns))
                         for p in root.findall(".//w:p", ns))
    else:
        raise ValueError("Upload a PDF, DOCX or TXT resume.")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) < 300:
        raise ValueError("Could not extract enough resume text from this file.")
    return text, suffix
