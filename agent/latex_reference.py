"""Validate and extract readable text from a pasted LaTeX resume."""

import re


def plain_text(source: str) -> str:
    if "\\begin{document}" in source:
        source = source.split("\\begin{document}", 1)[1]
        source = source.split("\\end{document}", 1)[0]
    text = re.sub(r"%[^\n]*", "", source)
    text = re.sub(r"\\[A-Za-z@]+(?:\[[^]]*\])?", " ", text)
    text = re.sub(r"[{}\\]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def reference(source: str) -> dict[str, str]:
    if not isinstance(source, str) or len(source.encode()) > 200_000:
        raise ValueError("LaTeX source must be under 200 KB")
    if "\\documentclass" not in source or "\\begin{document}" not in source or "\\end{document}" not in source:
        raise ValueError("Paste a complete LaTeX document")
    text = plain_text(source)
    if len(text) < 300:
        raise ValueError("The LaTeX resume needs at least 300 characters of readable text")
    return {"latex": source, "text": text, "filename": "reference.tex", "format": "tex"}
