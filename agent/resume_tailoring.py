"""Standalone JD-specific resume tailoring API.

Accepts a resume file and job description, then returns a verified tailored PDF and
measured requirement coverage. Only source-supported claims may be added.
"""

import base64
import hashlib
import html
import io
import logging
import os
import re
from pathlib import Path
from typing import Any

from langsmith import traceable
from langchain_core.messages import HumanMessage, SystemMessage
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from agent.codex_cli import CodexModel
from agent.resume_requirements import (
    classify_requirements,
    coverage,
    extract_pdf_text,
    extract_requirements,
    supporting_excerpt,
)
from agent.resume_files import parse_resume
from agent.resume_diagnostics import record

logger = logging.getLogger("agent.resume_tailoring")
_LOG_PATH = Path(__file__).resolve().parent.parent / "data" / "resume-tailoring.log"
TARGET_MATCH_PERCENT = 90
MAX_TAILOR_REVISIONS = 5


def _configure_local_logging():
    if any(getattr(handler, "baseFilename", None) == str(_LOG_PATH) for handler in logger.handlers):
        return
    _LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(_LOG_PATH, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    _LOG_PATH.chmod(0o600)


def configure_langsmith(env=os.environ) -> bool:
    """Enable LangSmith tracing when credentials are configured."""
    api_key = env.get("LANGSMITH_API_KEY", "").strip()
    enabled = env.get("LANGSMITH_TRACING", "true").strip().lower() not in {"0", "false", "no"}
    if not api_key or not enabled:
        return False
    os.environ["LANGSMITH_TRACING"] = "true"
    os.environ["LANGSMITH_API_KEY"] = api_key
    os.environ["LANGSMITH_PROJECT"] = env.get("LANGSMITH_PROJECT", "resume-tailoring").strip()
    if env.get("LANGSMITH_ENDPOINT"):
        os.environ["LANGSMITH_ENDPOINT"] = env["LANGSMITH_ENDPOINT"].strip()
    return True


_TAILORING_PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "resume_tailoring.md"
PLAIN_TEXT_SYSTEM = _TAILORING_PROMPT_PATH.read_text(encoding="utf-8")


def _plain_pdf(text: str, title: str, company: str) -> bytes:
    """Render tailored plain text directly into a conventional, searchable PDF."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter, rightMargin=.68 * inch,
                            leftMargin=.68 * inch, topMargin=.62 * inch,
                            bottomMargin=.62 * inch, title=f"{title} - Resume",
                            author="Resume")
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="ResumeName", parent=styles["Title"],
                              fontName="Helvetica-Bold", fontSize=17, leading=20,
                              alignment=TA_CENTER, textColor=colors.HexColor("#172554"),
                              spaceAfter=4))
    styles.add(ParagraphStyle(name="ResumeMeta", parent=styles["Normal"],
                              fontSize=9, leading=12, alignment=TA_CENTER,
                              textColor=colors.HexColor("#475569"), spaceAfter=12))
    styles.add(ParagraphStyle(name="ResumeBody", parent=styles["BodyText"],
                              fontName="Helvetica", fontSize=9.3, leading=12,
                              spaceAfter=4))
    styles.add(ParagraphStyle(name="ResumeSection", parent=styles["Heading2"],
                              fontName="Helvetica-Bold", fontSize=10.5, leading=13,
                              textColor=colors.HexColor("#172554"), spaceBefore=8,
                              spaceAfter=4, keepWithNext=True))
    story = [Paragraph(html.escape(title), styles["ResumeName"]),
             Paragraph(html.escape(company), styles["ResumeMeta"])]
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            story.append(Spacer(1, 3))
            continue
        is_bullet = bool(re.match(r"^(?:[-*•]|\d+[.)])\s+", line))
        content = re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", line) if is_bullet else line
        if (len(line) < 70 and line.upper() == line and re.search(r"[A-Z]", line)
                and not is_bullet):
            story.append(Paragraph(html.escape(line), styles["ResumeSection"]))
        else:
            prefix = "•  " if is_bullet else ""
            story.append(Paragraph(prefix + html.escape(content), styles["ResumeBody"]))
    doc.build(story)
    return buffer.getvalue()


def _tailor_plain_pdf(jd, resume_text, career_evidence, role, model,
                      pdf_text=extract_pdf_text, requirements=None, activity=None,
                      source_links=None):
    def report(message):
        if activity:
            activity(message)

    logger.info("extracting job requirements run_id=%s", role["id"])
    report("Checking the job description against your resume and answer bank")
    if requirements is None:
        requirements = extract_requirements(model, role, jd)
    if not requirements:
        raise ValueError(
            "No usable job requirements were extracted; refusing to create an unscored resume. "
            "Retry with the full job description or review the posting manually."
        )
    record(role["id"], "requirements_ready", count=len(requirements), requirements=requirements)
    evidence = classify_requirements(requirements, resume_text, career_evidence)
    supported = set(evidence["already_present"])
    supported.update(item["requirement"] for item in evidence["supported_missing"])
    source_links = source_links or {}
    source_link_context = (
        f"Resume source link: {source_links.get('resume', '') or 'not provided'}\n"
        f"Jobs question and answer bank source link: "
        f"{source_links.get('answer_bank', '') or 'not provided'}"
    )
    record(role["id"], "evidence_classified", baseline_percent=evidence["baseline_percent"],
           achievable_percent=evidence["achievable_percent"],
           supported=[item["requirement"] for item in evidence["supported_missing"]],
           unsupported=evidence["unsupported"])
    report(f"Evidence check: {evidence['baseline_percent']}% already present; "
           f"up to {evidence['achievable_percent']}% supported by your materials")
    prompt = (
        f"ROLE: {role['title']} at {role['company']}\n\nJOB DESCRIPTION:\n{jd[:12000]}\n\n"
        f"SUPPORTED JD GAPS AND SOURCE EVIDENCE:\n" +
        "\n".join(f"- {item['requirement']}: {item['evidence']}"
                  for item in evidence["supported_missing"]) +
        f"\n\nUNSUPPORTED JD REQUIREMENTS (do not add): {', '.join(evidence['unsupported'])}\n\n"
        f"SOURCE DOCUMENT LINKS (provenance only):\n{source_link_context}\n\n"
        f"REFERENCE RESUME (source of truth):\n{resume_text[:24000]}\n\n"
        f"VERIFIED CAREER EVIDENCE:\n{career_evidence[:20000]}"
    )
    logger.info("requesting plain-text resume edit run_id=%s input_chars=%d",
                role["id"], len(prompt))
    record(role["id"], "plain_edit_started", prompt_chars=len(prompt))
    report("Requesting a source-grounded resume edit")
    def edit(text):
        messages = [SystemMessage(content=PLAIN_TEXT_SYSTEM), HumanMessage(content=text)]
        if hasattr(model, "invoke_text"):
            return model.invoke_text(messages).strip()
        reply = model.invoke(messages)
        return (reply.content if hasattr(reply, "content") else str(reply)).strip()

    source_numbers = set(re.findall(r"\b\d+(?:\.\d+)?\b", resume_text))

    def clean(text):
        text = text.strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:text|markdown)?\s*|\s*```$", "", text).strip()
        return text

    def preserve_numbers(text):
        omitted = source_numbers - set(re.findall(r"\b\d+(?:\.\d+)?\b", text))
        if not omitted:
            return text
        report("Asking for a correction to restore source numbers omitted in the resume edit")
        correction = (
            "Revise the tailored resume below. Restore every source number listed here in its "
            "original factual context, preserving dates and metrics exactly. Keep the existing "
            "section order and make no other factual changes. Return the complete resume as plain text.\n\n"
            f"SOURCE NUMBERS TO PRESERVE: {', '.join(sorted(omitted))}\n\n"
            f"REFERENCE RESUME:\n{resume_text[:24000]}\n\nCURRENT TAILORED RESUME:\n{text[:24000]}"
        )
        corrected = clean(edit(correction))
        if len(corrected) >= 300:
            text = corrected
        if source_numbers - set(re.findall(r"\b\d+(?:\.\d+)?\b", text)):
            report("Some source numbers remain absent after correction; review the resume PDF")
        return text

    def validate_and_score(text):
        if len(text) < 300:
            raise ValueError("The model returned too little resume text to create a PDF")
        unsupported = [item for item in requirements if supporting_excerpt(text, item)
                       and item not in supported]
        if unsupported:
            raise ValueError("Tailored text contains JD requirements without source evidence: "
                             + ", ".join(unsupported[:5]))
        allowed_numbers = set(re.findall(r"\b\d+(?:\.\d+)?\b", resume_text + "\n" + career_evidence))
        added_numbers = set(re.findall(r"\b\d+(?:\.\d+)?\b", text)) - allowed_numbers
        if added_numbers:
            raise ValueError("Tailored text contains unsupported numbers: "
                             + ", ".join(sorted(added_numbers)[:5]))
        pdf = _plain_pdf(text, role["title"], role["company"])
        extracted = pdf_text(pdf)
        score, missing = coverage(requirements, extracted)
        record(role["id"], "plain_pdf_scored", score=score, missing=missing,
               extracted_chars=len(extracted))
        return {"pdf": pdf, "score": score, "missing": missing}

    candidate = preserve_numbers(clean(edit(prompt)))
    record(role["id"], "plain_edit_returned", chars=len(candidate),
           sha256=hashlib.sha256(candidate.encode()).hexdigest())
    report("Resume edit received; checking supported JD requirements and source numbers")
    best = validate_and_score(candidate)
    revisions = 0
    stop_reason = "target reached" if best["score"] >= TARGET_MATCH_PERCENT else "no supported gaps remain"
    while best["score"] < TARGET_MATCH_PERCENT and revisions < MAX_TAILOR_REVISIONS:
        refinable = [item for item in best["missing"] if item in supported]
        if not refinable:
            stop_reason = "remaining JD requirements have no source evidence"
            break
        revision = revisions + 1
        report(f"Resume refinement {revision}/{MAX_TAILOR_REVISIONS}: "
               f"{best['score']}% coverage; improving source-supported JD wording")
        evidence_lines = []
        for requirement in refinable:
            excerpt = supporting_excerpt(resume_text, requirement) or supporting_excerpt(
                career_evidence, requirement
            )
            if excerpt:
                evidence_lines.append(f"- {requirement}: {excerpt}")
        refinement = (
            f"ROLE: {role['title']} at {role['company']}\n\n"
            f"JOB DESCRIPTION:\n{jd[:12000]}\n\n"
            "Revise the current resume only to make these source-supported requirements clearer. "
            "Use the wording below only where it accurately describes the supplied evidence. "
            "Keep section order, employers, titles, dates, metrics, and all factual claims. Do not "
            "invent or imply experience beyond the reference resume or verified career evidence. "
            "Do not add any unsupported JD requirement. Return the full resume as plain text.\n\n"
            f"SUPPORTED REQUIREMENTS TO CLARIFY:\n{chr(10).join(evidence_lines)}\n\n"
            f"UNSUPPORTED REQUIREMENTS (must remain absent): {', '.join(evidence['unsupported'])}\n\n"
            f"SOURCE DOCUMENT LINKS (provenance only):\n{source_link_context}\n\n"
            f"REFERENCE RESUME:\n{resume_text[:24000]}\n\n"
            f"VERIFIED CAREER EVIDENCE:\n{career_evidence[:20000]}\n\n"
            f"CURRENT TAILORED RESUME:\n{candidate[:24000]}"
        )
        revised = preserve_numbers(clean(edit(refinement)))
        scored = validate_and_score(revised)
        revisions += 1
        record(role["id"], "plain_edit_refined", revision=revisions,
               score=scored["score"], chars=len(revised),
               sha256=hashlib.sha256(revised.encode()).hexdigest())
        if scored["score"] <= best["score"]:
            stop_reason = "coverage stopped improving"
            break
        candidate, best = revised, scored
        if best["score"] >= TARGET_MATCH_PERCENT:
            stop_reason = "target reached"
            break
        stop_reason = "maximum refinements reached"

    report(f"Resume tailoring stopped at {best['score']}% after {revisions} refinement(s): {stop_reason}")
    record(role["id"], "plain_pdf_rendered", bytes=len(best["pdf"]),
           sha256=hashlib.sha256(best["pdf"]).hexdigest(),
           score=best["score"], revisions=revisions, stop_reason=stop_reason)
    return {"pdf": best["pdf"], "requirements": requirements, "missing": best["missing"],
            "unsupported": evidence["unsupported"], "score": best["score"],
            "baseline": evidence["baseline_percent"], "achievable": evidence["achievable_percent"],
            "revisions": revisions, "stop_reason": stop_reason}


@traceable(name="tailor_resume_for_job", run_type="chain")
def tailor_resume(jd: str, resume_path: str | Path, *, output_path: str | Path | None = None,
                  career_evidence: str = "", company: str = "Target company",
                  title: str = "Target role", model: Any = None,
                  pdf_text=None, source_links: dict[str, str] | None = None) -> dict:
    """Tailor one resume to a JD and return a verified PDF plus coverage report.

    LangSmith traces are opt-in through LANGSMITH_API_KEY and LANGSMITH_TRACING. Trace
    inputs contain the supplied JD and resume text; do not enable remote tracing for
    materials that must remain local.
    """
    _configure_local_logging()
    path = Path(resume_path)
    logger.info("resume tailoring started file=%s jd_chars=%d", path.name, len(jd or ""))
    if not jd or len(jd.strip()) < 400:
        raise ValueError("Provide a complete job description of at least 400 characters.")
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    resume_text, suffix = parse_resume(path.name, encoded)
    source_text = resume_text
    run_id = "standalone:" + hashlib.sha256((jd + source_text).encode()).hexdigest()[:20]
    role = {"id": run_id, "title": title, "company": company}
    traced = configure_langsmith()
    record(run_id, "standalone_started", resume_format=suffix, output_format="pdf",
           jd_chars=len(jd),
           resume_chars=len(resume_text), evidence_chars=len(career_evidence),
           langsmith_enabled=traced)
    logger.info("inputs parsed format=%s resume_chars=%d langsmith=%s", suffix, len(resume_text), traced)
    try:
        active_model = model or CodexModel()
        result = _tailor_plain_pdf(jd, source_text, career_evidence, role, active_model,
                                   pdf_text=pdf_text or extract_pdf_text,
                                   source_links=source_links)
        pdf = result["pdf"]
        metrics = {"match_percent": result["score"], "draft_match_percent": result["score"],
                   "requirements": result["requirements"],
                   "missing_requirements": result["missing"],
                   "unsupported_requirements": result["unsupported"],
                   "baseline_percent": result["baseline"], "achievable_percent": result["achievable"]}
    except Exception:
        logger.exception("resume tailoring failed run_id=%s", run_id)
        record(run_id, "standalone_failed")
        raise
    if output_path:
        destination = Path(output_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(pdf)
        destination.chmod(0o600)
        logger.info("tailored PDF written path=%s bytes=%d", destination, len(pdf))
    logger.info("tailoring complete coverage=%s pdf_bytes=%d", metrics["match_percent"], len(pdf))
    return {"pdf": pdf,
            "filename": f"{re.sub(r'[^a-zA-Z0-9_-]+', '-', title).strip('-') or 'resume'}.pdf",
            **metrics, "output_format": "pdf", "run_id": run_id}
