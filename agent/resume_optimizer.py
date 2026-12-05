"""Input handling for the local Resume Optimizer service."""

import base64
import ipaddress
import re
import socket
import tempfile
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

from agent.job_details import MIN_USEFUL_CHARS, to_text
from agent.resume_files import parse_resume
from agent.resume_requirements import extract_pdf_text
from agent.resume_tailoring import tailor_resume

MAX_SOURCE_BYTES = 5_000_000
MAX_INPUT_CHARS = 100_000
MAX_REDIRECTS = 5


def _public_url(url: str) -> str:
    parsed = urlsplit(url.strip())
    if parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Use a public HTTP or HTTPS link for the job description or resume.")
    try:
        default_port = 443 if parsed.scheme == "https" else 80
        addresses = {item[4][0] for item in socket.getaddrinfo(parsed.hostname, parsed.port or default_port)}
        if not addresses or any(not ipaddress.ip_address(address).is_global for address in addresses):
            raise ValueError("Links to private or local network addresses are not allowed.")
    except socket.gaierror as error:
        raise ValueError("The supplied link could not be reached.") from error
    return url


def _download(url: str) -> tuple[bytes, str, str]:
    """Fetch a public URL while validating every redirect and bounding response size."""
    current = url
    try:
        with httpx.Client(timeout=20, follow_redirects=False, trust_env=False) as client:
            for _ in range(MAX_REDIRECTS + 1):
                current = _public_url(current)
                with client.stream("GET", current, headers={"User-Agent": "JobsAgentResumeOptimizer/1.0"}) as response:
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            raise ValueError("The supplied link redirected without a destination.")
                        current = urljoin(current, location)
                        continue
                    response.raise_for_status()
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_SOURCE_BYTES:
                            raise ValueError("Linked files must be 5 MB or smaller.")
                    name = Path(urlsplit(current).path).name or "source.txt"
                    return bytes(body), response.headers.get("content-type", "").lower(), name
    except httpx.HTTPError as error:
        raise ValueError("The supplied public link could not be read.") from error
    raise ValueError("The supplied link redirected too many times.")


def _resume_text(data: dict) -> str:
    pasted = data.get("resume_text", "").strip()
    url = data.get("resume_url", "").strip()
    encoded = data.get("resume_content", "")
    sources = sum(bool(value) for value in (pasted, url, encoded))
    if sources != 1:
        raise ValueError("Provide exactly one resume source: paste text, enter a link, or upload a file.")
    if pasted:
        if len(pasted) > MAX_INPUT_CHARS:
            raise ValueError("Pasted resume text must be 100,000 characters or fewer.")
        text = pasted
    elif encoded:
        text, _ = parse_resume(data.get("resume_filename", "resume.txt"), encoded)
    else:
        raw, content_type, name = _download(url)
        suffix = Path(name).suffix.lower()
        if suffix in {".pdf", ".docx"} or "pdf" in content_type or "wordprocessingml" in content_type:
            inferred = suffix.lstrip(".") or ("pdf" if "pdf" in content_type else "docx")
            text, _ = parse_resume(f"resume.{inferred}", base64.b64encode(raw).decode("ascii"))
        else:
            text = to_text(raw.decode("utf-8-sig", errors="replace")) if "html" in content_type or raw.lstrip().startswith(b"<") else raw.decode("utf-8-sig", errors="replace")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) < 300:
        raise ValueError("Could not read enough resume text. Use a readable PDF, DOCX, TXT, Markdown, or public source page.")
    return text


def _job_description(data: dict) -> str:
    pasted = data.get("job_description", "").strip()
    url = data.get("job_url", "").strip()
    if bool(pasted) == bool(url):
        raise ValueError("Paste a job description or enter its public link.")
    if pasted:
        if len(pasted) > MAX_INPUT_CHARS:
            raise ValueError("Pasted job description must be 100,000 characters or fewer.")
        description = pasted
    else:
        raw, content_type, _ = _download(url)
        description = to_text(raw.decode("utf-8", errors="replace")) if "html" in content_type or raw.lstrip().startswith(b"<") else raw.decode("utf-8", errors="replace")
    if len(description) < MIN_USEFUL_CHARS:
        raise ValueError("The job description needs at least 400 readable characters.")
    return description[:12000]


def optimize_resume(data: dict) -> dict:
    """Tailor a supplied resume to one job and return a verified downloadable PDF."""
    if not isinstance(data, dict):
        raise ValueError("Invalid optimizer input.")
    jd = _job_description(data)
    resume = _resume_text(data)
    title = str(data.get("title", "Target role")).strip()[:100] or "Target role"
    company = str(data.get("company", "Target company")).strip()[:100] or "Target company"
    # Reuse the existing source-grounded pipeline, then remove the temporary input file.
    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", encoding="utf-8", delete=True) as source:
        source.write(resume)
        source.flush()
        result = tailor_resume(
            jd, source.name, company=company, title=title,
            source_links={
                "resume": str(data.get("resume_url", "")).strip(),
                "answer_bank": str(data.get("answer_bank_url", "")).strip(),
            },
        )
    return {
        "filename": result["filename"],
        "pdf_base64": base64.b64encode(result["pdf"]).decode("ascii"),
        "resume_text": extract_pdf_text(result["pdf"]),
        "match_percent": result["match_percent"],
        "baseline_percent": result["baseline_percent"],
        "achievable_percent": result["achievable_percent"],
        "requirements": result["requirements"],
        "missing_requirements": result["missing_requirements"],
        "unsupported_requirements": result["unsupported_requirements"],
    }
