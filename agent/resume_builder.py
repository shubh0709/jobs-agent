"""Build, verify, and cache a tailored resume PDF for an application."""

import base64
from datetime import UTC, datetime
import hashlib
import json

import httpx

from agent.codex_cli import CodexModel
from agent.job_details import MIN_USEFUL_CHARS, describe
from agent.resume_diagnostics import record as record_diagnostic
from agent.resume_requirements import classify_requirements, extract_pdf_text, extract_requirements
from agent.resume_files import latex_to_text

ALGORITHM_VERSION = "plain-resume-v3"


def build_resume_for_role(store, role, reference_resume, *, model=None,
                          description=None, requirements=None,
                          activity=None, evidence_text="", pdf_text=extract_pdf_text,
                          regenerate=False, source_links=None):
    """Tailor extracted resume text, render a searchable PDF, and store its version."""
    def report(message):
        record_diagnostic(role["id"], "activity", message=message)
        if activity:
            activity(message)

    source_text = reference_resume.get("text", "")
    if reference_resume.get("format") == "tex" and reference_resume.get("latex"):
        source_text = latex_to_text(reference_resume["latex"])
    if len(source_text.strip()) < 300:
        raise ValueError("Save a readable PDF, DOCX or TXT resume in Settings before applying.")
    record_diagnostic(role["id"], "inputs", reference_text_chars=len(source_text),
                      answer_chars=len(evidence_text), description_supplied=description is not None,
                      regenerate=regenerate)
    if description is None:
        with httpx.Client(follow_redirects=True, timeout=20) as client:
            description = describe(client, role)
    if len(description) < MIN_USEFUL_CHARS:
        record_diagnostic(role["id"], "description_rejected", chars=len(description))
        raise ValueError("Job description could not be read for this role")
    record_diagnostic(role["id"], "description_ready", chars=len(description))

    model = model or CodexModel(observer=report)
    report("Extracting concrete requirements from the job description")
    try:
        if requirements is None:
            requirements = extract_requirements(model, role, description)
    except Exception as error:
        record_diagnostic(role["id"], "requirements_failed", error_type=type(error).__name__)
        raise
    record_diagnostic(role["id"], "requirements", count=len(requirements), requirements=requirements)
    evidence_report = classify_requirements(requirements, source_text, evidence_text)
    report(f"Found {len(requirements)} measurable job requirement(s) to check against your resume and answer bank")
    if len(requirements) < 3:
        report("Fewer than 3 measurable requirements were found; this resume will need manual review before submission")
    report(f"Evidence check: {len(evidence_report['already_present'])} requirements already appear in your resume; "
           f"{len(evidence_report['supported_missing'])} have evidence in your answer bank and may be added; "
           f"{len(evidence_report['unsupported'])} have no evidence in either source and will be left out. "
           f"Coverage: {evidence_report['baseline_percent']}% now, up to "
           f"{evidence_report['achievable_percent']}% with supported additions.")
    if evidence_report["unsupported"]:
        report("Left out because no supporting evidence was found: "
               + ", ".join(evidence_report["unsupported"]))
    record_diagnostic(role["id"], "evidence_classified",
                      present=evidence_report["already_present"],
                      addable=[item["requirement"] for item in evidence_report["supported_missing"]],
                      unsupported=evidence_report["unsupported"])

    source_links = source_links or {}
    fingerprint = hashlib.sha256((ALGORITHM_VERSION + "\0" + source_text + "\0" + description +
                                  "\0" + evidence_text + "\0" +
                                  json.dumps(source_links, sort_keys=True)).encode()).hexdigest()[:16]
    version_id = f"{role['id']}:{fingerprint}"
    existing = store.get("resume_version", version_id)
    same_draft = bool(existing and existing.get("requirements") == requirements
                      and existing.get("pdf_base64"))
    if (same_draft and existing.get("pdf_base64") and existing.get("pdf_match_percent") is not None
            and not regenerate):
        record_diagnostic(role["id"], "cache_reused", version_id=version_id,
                          pdf_score=existing["pdf_match_percent"])
        report("Reusing a verified PDF for this role")
        return existing

    from agent.resume_tailoring import _tailor_plain_pdf
    report("Tailoring the resume text for this role")
    try:
        tailored = _tailor_plain_pdf(description, source_text, evidence_text, role, model,
                                     pdf_text=pdf_text, requirements=requirements, activity=report,
                                     source_links=source_links)
    except Exception as error:
        record_diagnostic(role["id"], "plain_tailoring_failed", error_type=type(error).__name__)
        raise
    pdf = tailored["pdf"]
    pdf_score, pdf_missing = tailored["score"], tailored["missing"]
    pdf_sha256 = hashlib.sha256(pdf).hexdigest()
    record = {"role_id": role["id"], "company": role["company"], "title": role["title"],
              "reference_sha256": hashlib.sha256(source_text.encode()).hexdigest(),
              "source_links": source_links or {},
              "filename": "resume.pdf", "format": "pdf", "status": "ready",
              "created_at": datetime.now(UTC).isoformat(),
              "pdf_base64": base64.b64encode(pdf).decode("ascii"),
              "pdf_sha256": pdf_sha256, "pdf_match_percent": pdf_score,
              "match_percent": pdf_score, "draft_match_percent": pdf_score,
              "requirements": tailored["requirements"], "missing_requirements": pdf_missing,
              "baseline_percent": tailored["baseline"],
              "achievable_percent": tailored["achievable"],
              "tailoring_revisions": tailored.get("revisions", 0),
              "tailoring_stop_reason": tailored.get("stop_reason", ""),
              "unsupported_requirements": tailored["unsupported"],
              "supported_missing": classify_requirements(tailored["requirements"], source_text,
                                                           evidence_text)["supported_missing"],
              "pdf_lost_requirements": [],
              "unresolved_supported": [item["requirement"] for item in evidence_report["supported_missing"]
                                       if item["requirement"] in pdf_missing]}
    if existing and existing.get("pdf_base64") and not regenerate and existing.get("pdf_sha256") == pdf_sha256:
        return existing
    if not hasattr(store, "location") and len(json.dumps(record).encode()) > 380_000:
        raise ValueError("Generated resume exceeds the database record size limit")
    store.put("resume_version", version_id, record)
    record_diagnostic(role["id"], "version_saved", version_id=version_id,
                      pdf_score=pdf_score, missing=pdf_missing)
    report(f"PDF created and verified in-process: {pdf_score}% of tracked job requirements found")
    return {"id": version_id, **record}
