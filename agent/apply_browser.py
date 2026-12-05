"""Prepare applications in Chrome and submit only a reviewed role on request."""

import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import re
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx
from playwright.sync_api import sync_playwright

from agent.application_sources import answer_bank, answer_bank_from_text
from agent.job_details import MAX_CHARS, MIN_USEFUL_CHARS, describe
from agent.resume_diagnostics import record as record_diagnostic

CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
PERSONAL_CHROME_PROFILE = Path.home() / "Library/Application Support/Google/Chrome"
RESUME_DIR = Path(__file__).resolve().parent.parent / "data" / "application-resumes"


def _job_description(role, page) -> str:
    """Read a usable job description, falling back to the signed-in Chrome page."""
    with httpx.Client(follow_redirects=True, timeout=20) as client:
        description = describe(client, role)
    if len(description) >= MIN_USEFUL_CHARS:
        return description
    for selector in ("[data-automation-id=jobPostingDescription]", "main", "article"):
        region = page.locator(selector).first
        if region.count() and region.is_visible():
            text = " ".join(region.inner_text().split())
            if len(text) >= MIN_USEFUL_CHARS:
                return text[:MAX_CHARS]
    return description


def _save_pdf(role_id: str, version: dict) -> Path:
    """Keep the exact generated PDF on the laptop for audit and CDP upload."""
    raw = base64.b64decode(version["pdf_base64"], validate=True)
    if not raw.startswith(b"%PDF-") or hashlib.sha256(raw).hexdigest() != version["pdf_sha256"]:
        raise ValueError("The generated resume PDF failed verification")
    RESUME_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{hashlib.sha256(role_id.encode()).hexdigest()[:12]}-{version['pdf_sha256'][:16]}.pdf"
    path = RESUME_DIR / name
    path.write_bytes(raw)
    path.chmod(0o600)
    return path


def _isolated_profile(store, temp: str) -> Path:
    return Path(store.location).parent / "chrome-profile" if hasattr(store, "location") else Path(temp) / "chrome-profile"


def _debug_endpoint(profile: Path, *, allow_saved: bool = False) -> tuple[str, int] | None:
    """Read Chrome's local DevTools endpoint without inspecting browser data."""
    names = ("DevToolsActivePort", "jobs-agent-cdp-endpoint") if allow_saved else ("DevToolsActivePort",)
    for name in names:
        try:
            lines = (profile / name).read_text().splitlines()
            port = int(lines[0])
            path = lines[1]
            if 1 <= port <= 65535 and path.startswith("/devtools/browser/"):
                return f"ws://127.0.0.1:{port}{path}", port
        except (OSError, ValueError, IndexError):
            pass
    return None


def personal_chrome_ready() -> bool:
    endpoint = _debug_endpoint(PERSONAL_CHROME_PROFILE)
    if endpoint is None:
        return False
    try:
        with socket.create_connection(("127.0.0.1", endpoint[1]), timeout=0.3):
            return True
    except OSError:
        return False


def _connect_chrome(playwright, store, mode: str, temp: str):
    if mode == "personal":
        endpoint = _debug_endpoint(PERSONAL_CHROME_PROFILE)
        if endpoint is None:
            raise RuntimeError("Enable Remote Debugging in your signed-in Chrome at chrome://inspect/#remote-debugging, then try again.")
        try:
            return playwright.chromium.connect_over_cdp(endpoint[0], timeout=15000), endpoint[1]
        except Exception as error:
            raise RuntimeError("Could not connect to signed-in Chrome. Allow Chrome's connection prompt and try again.") from error
    if mode != "isolated":
        raise ValueError("Choose signed-in Chrome or isolated Chrome.")
    if not CHROME.exists():
        raise RuntimeError("Google Chrome is not installed in /Applications.")
    profile = _isolated_profile(store, temp)
    existing = _debug_endpoint(profile, allow_saved=True)
    if existing:
        try:
            return playwright.chromium.connect_over_cdp(existing[0], timeout=3000), existing[1]
        except Exception:
            pass  # A stale port file is harmless; start the profile again.
    subprocess.Popen([str(CHROME), "--remote-debugging-port=0",
                      f"--user-data-dir={profile}", "--no-first-run", "about:blank"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    for _ in range(30):
        endpoint = _debug_endpoint(profile, allow_saved=True)
        if endpoint:
            try:
                return playwright.chromium.connect_over_cdp(endpoint[0]), endpoint[1]
            except Exception:
                pass
        time.sleep(0.3)
    raise RuntimeError("Isolated Chrome did not open its CDP connection.")


def open_isolated_chrome(store, email: str) -> None:
    """Open the persistent application profile so its owner can sign in once."""
    if not CHROME.exists():
        raise RuntimeError("Google Chrome is not installed in /Applications.")
    if not email or "@" not in email:
        raise ValueError("Save the isolated Chrome Google account in Settings first.")
    profile = _isolated_profile(store, tempfile.gettempdir())
    target = f"https://mail.google.com/mail/?authuser={quote(email)}"
    args = [str(CHROME), "--remote-debugging-port=0",
            f"--user-data-dir={profile}", "--no-first-run", target]
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def _answer(label: str, answers: dict[str, str], profile: dict[str, str] | None = None) -> str:
    normalized = re.sub(r"\W+", " ", label.casefold()).strip()
    profile = profile or {}
    full_name = profile.get("name", "").strip()
    fields = {
        "full name": full_name, "name": full_name,
        "first name": full_name.split()[0] if full_name else "",
        "last name": full_name.split()[-1] if len(full_name.split()) > 1 else "",
        "email": profile.get("email", ""), "email address": profile.get("email", ""),
        "phone": profile.get("phone", ""), "phone number": profile.get("phone", ""),
        "mobile number": profile.get("phone", ""),
        "linkedin": profile.get("linkedin_url", ""), "linkedin url": profile.get("linkedin_url", ""),
        "portfolio": profile.get("portfolio_url", ""), "portfolio url": profile.get("portfolio_url", ""),
        "github": profile.get("github_url", ""), "github url": profile.get("github_url", ""),
    }
    if fields.get(normalized):
        return fields[normalized]
    for question, answer in answers.items():
        key = re.sub(r"\W+", " ", question).strip()
        if key == normalized or (len(key) > 15 and key in normalized):
            return answer
    # Only unambiguous contact fields are derived from the verified answer bank.
    contact = answers.get("contact details and resume link", "")
    if normalized in ("email", "email address"):
        match = re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", contact)
        return match.group() if match else ""
    if normalized in ("phone", "phone number", "mobile number"):
        match = re.search(r"\+\d{10,15}", contact)
        return match.group() if match else ""
    return ""


def _show_cursor(page, locator) -> None:
    """Show the CDP pointer in the page so browser actions are visible to the user."""
    box = locator.bounding_box(timeout=3000)
    if not box:
        return
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.evaluate("""({x, y}) => {
      let cursor = document.getElementById('jobs-agent-cursor');
      if (!cursor) {
        cursor = document.createElement('div'); cursor.id = 'jobs-agent-cursor';
        cursor.style.cssText = 'position:fixed;z-index:2147483647;pointer-events:none;width:18px;height:18px;border:2px solid #3b82f6;border-radius:50%;background:#3b82f655;box-shadow:0 0 0 4px #3b82f633;transition:left .2s,top .2s';
        document.documentElement.append(cursor);
      }
      cursor.style.left = `${x - 9}px`; cursor.style.top = `${y - 9}px`;
    }""", {"x": x, "y": y})
    page.mouse.move(x, y, steps=8)


def _visible_click(page, locator, *, timeout=10000) -> None:
    try:
        _show_cursor(page, locator)
    except Exception:  # cursor feedback must not block a valid control
        pass
    locator.click(timeout=timeout)


def _decline_cookie_consent(page) -> bool:
    """Dismiss a visible cookie dialog using a decline option when offered."""
    dialogs = page.locator('[role="dialog"], dialog')
    decline = re.compile(r"(?:i do not accept|reject(?: all)?|decline|only necessary)", re.IGNORECASE)
    for index in range(min(dialogs.count(), 10)):
        dialog = dialogs.nth(index)
        try:
            if not dialog.is_visible() or not re.search(r"cookie|consent", dialog.inner_text(), re.IGNORECASE):
                continue
            buttons = dialog.locator("button, input[type=button]")
            for button_index in range(min(buttons.count(), 20)):
                button = buttons.nth(button_index)
                label = button.evaluate("e => (e.value || e.innerText || e.getAttribute('aria-label') || '').trim()")
                if button.is_visible() and button.is_enabled() and decline.fullmatch(label):
                    _visible_click(page, button, timeout=5000)
                    return True
        except Exception:  # noqa: BLE001 - consent banners vary and must not block review
            continue
    return False


def _fill(page, answers: dict[str, str], resume_path: Path, profile: dict[str, str],
          *, include_details: bool = False):
    pending = []
    filled_fields = []
    visible_fields = 0
    uploaded_resume = False
    fields = page.locator("input, textarea, select")
    for index in range(min(fields.count(), 120)):
        field = fields.nth(index)
        try:
            if field.is_disabled():
                continue
            info = field.evaluate("""e => ({type:e.type, label:e.labels?.[0]?.innerText ||
              e.getAttribute('aria-label') || e.placeholder || e.name || '', required:e.required})""")
            kind, label = info["type"], info["label"].strip()
            if kind == "file":
                if "resume" in label.casefold() or "cv" in label.casefold():
                    field.set_input_files(str(resume_path))
                    uploaded_resume = bool(field.evaluate("e => e.files?.length"))
                    if uploaded_resume:
                        filled_fields.append({"label": label or "Resume/CV", "type": "file",
                                              "value": resume_path.name})
                    visible_fields += 1
                elif info["required"]:
                    pending.append(label or "Required file upload")
                continue
            if not field.is_visible():
                continue
            if kind in ("hidden", "submit", "button", "checkbox", "radio", "password"):
                if kind in ("checkbox", "radio") and info["required"]:
                    pending.append(label or "Required selection")
                continue
            visible_fields += 1
            if field.input_value().strip():
                continue
            answer = _answer(label, answers, profile)
            if answer and kind in ("text", "email", "tel", "number", "textarea", "select-one"):
                try:
                    try:
                        _show_cursor(page, field)
                    except Exception:
                        pass
                    if kind == "select-one":
                        field.select_option(label=answer)
                    else:
                        field.fill(answer)
                    filled_fields.append({"label": label or f"Form field {index + 1}",
                                          "type": kind,
                                          "value": answer if kind == "select-one" else field.input_value()})
                except Exception:  # noqa: BLE001 - form controls vary by employer
                    pending.append(label)
            elif info["required"]:
                pending.append(label or "A required field has no readable label")
        except Exception:  # noqa: BLE001 - record a field to review if inspection fails
            pending.append(f"Could not inspect form field {index + 1}")
    result = (pending, visible_fields, uploaded_resume)
    return (*result, filled_fields) if include_details else result


def _final_submit(page):
    controls = page.locator("button[type=submit], input[type=submit]")
    candidates = [controls.nth(i) for i in range(controls.count())
                  if controls.nth(i).is_visible() and controls.nth(i).is_enabled()
                  and re.fullmatch(r"submit(?: application)?",
                                   controls.nth(i).evaluate("e => (e.value || e.innerText || '').trim()"), re.IGNORECASE)]
    return candidates[0] if len(candidates) == 1 else None


def _submit_and_check(page) -> str:
    """Click once; a receipt is needed before treating the role as applied."""
    control = _final_submit(page)
    if control is None:
        return "needs review"
    if not control.evaluate("element => element.form?.checkValidity() ?? true"):
        return "needs answers"
    try:
        _visible_click(page, control, timeout=10000)
        page.wait_for_timeout(1500)
        receipt = page.get_by_text(re.compile(
            r"(application (?:has been |was )?(?:submitted|received)|thank you for applying|"
            r"thanks for applying|successfully applied)", re.IGNORECASE)).first
        return "submitted" if receipt.count() and receipt.is_visible() else "submit clicked"
    except Exception:  # noqa: BLE001 - a navigation can break CDP after the site accepted the form
        return "submit uncertain"


def _next_step(page):
    controls = page.locator("button, input[type=button], input[type=submit]")
    candidates = [controls.nth(i) for i in range(min(controls.count(), 80))
                  if controls.nth(i).is_visible() and controls.nth(i).is_enabled()
                  and re.fullmatch(r"(?:next|continue|save and continue)",
                                   controls.nth(i).evaluate("e => (e.value || e.innerText || '').trim()"),
                                   re.IGNORECASE)]
    return candidates[0] if len(candidates) == 1 else None


def _complete_form(page, answers, resume_path, profile, auto_submit, *, include_details: bool = False):
    """Fill up to five pages, stopping whenever the next action is unclear."""
    pending = []
    uploaded_resume = False
    filled_fields = []
    for _ in range(5):
        fill_result = _fill(page, answers, resume_path, profile, include_details=True)
        if len(fill_result) == 3:  # tolerate existing integrations that return the original tuple
            pending, fields, uploaded = fill_result
            filled = []
        else:
            pending, fields, uploaded, filled = fill_result
        filled_fields.extend(filled)
        uploaded_resume |= uploaded
        if pending:
            result = ("needs answers", pending)
            return (*result, filled_fields, uploaded_resume) if include_details else result
        if not fields:
            result = ("opened", pending)
            return (*result, filled_fields, uploaded_resume) if include_details else result
        if not auto_submit:
            result = ("review", pending)
            return (*result, filled_fields, uploaded_resume) if include_details else result
        if _final_submit(page) is not None:
            if not uploaded_resume:
                result = ("needs review", ["Confirm the tailored PDF is attached"])
                return (*result, filled_fields, uploaded_resume) if include_details else result
            result = (_submit_and_check(page), pending)
            return (*result, filled_fields, uploaded_resume) if include_details else result
        next_control = _next_step(page)
        if next_control is None:
            result = ("needs review", pending)
            return (*result, filled_fields, uploaded_resume) if include_details else result
        if not next_control.evaluate("element => element.form?.checkValidity() ?? true"):
            result = ("needs answers", ["Complete required fields on this step"])
            return (*result, filled_fields, uploaded_resume) if include_details else result
        try:
            _visible_click(page, next_control, timeout=10000)
            page.wait_for_timeout(1000)
        except Exception:  # noqa: BLE001 - a step may navigate or open an unsupported dialog
            result = ("needs review", ["Check the next application step"])
            return (*result, filled_fields, uploaded_resume) if include_details else result
    result = ("needs review", ["More than five application steps"])
    return (*result, filled_fields, uploaded_resume) if include_details else result


def _update_latest_application_history(store, role_id: str, updates: dict) -> None:
    records = [item for item in store.list("application_history") if item.get("role_id") == role_id]
    if not records:
        return
    latest = max(records, key=lambda item: item.get("completed_at", ""))
    history_id = latest["id"]
    fields = {key: value for key, value in latest.items() if key not in ("kind", "id")}
    fields.update(updates)
    store.put("application_history", history_id, fields)


def prepare_selected(env, store, ids: list[str], emit, *, auto_submit: bool = False,
                     browser_mode: str = "isolated", update=None, activity=None,
                     max_concurrency: int = 3, regenerate_resumes: bool = False) -> dict:
    """Prepare selected roles in the chosen Chrome session using verified answers."""
    if browser_mode not in ("isolated", "personal"):
        raise ValueError("Choose signed-in Chrome or isolated Chrome.")
    settings = store.get("application_settings", "current") or {}
    answer_url = settings.get("answer_doc_url", "")
    saved_answers = store.get("application_answers", "current") or {}
    emit("apply", "Reading the current resume and optional answer document")
    if answer_url:
        try:
            answers = answer_bank(env, answer_url)
            store.put("application_answers", "current", {
                "text": "\n".join(f"Q{index:03d} | {question}\nAnswer: {answer}"
                                  for index, (question, answer) in enumerate(answers.items(), 1)),
                "filename": "Google Doc snapshot", "source_url": answer_url,
            })
        except Exception:  # use only a snapshot of this exact Doc
            if saved_answers.get("source_url") == answer_url and saved_answers.get("text"):
                emit("apply", "Google Drive unavailable; using the saved answer snapshot. Check recent answers before submitting.")
                answers = answer_bank_from_text(saved_answers["text"])
            else:
                emit("apply", "Answer document unavailable; continuing with resume and JD. Required form answers will need review.")
                answers = {}
    else:
        answers = answer_bank_from_text(saved_answers.get("text", ""))
    if not answers:
        emit("apply", "No verified answer bank; resume tailoring will use the reference resume and JD")
    career_evidence = "\n".join(answer for answer in answers.values())
    reference_resume = store.get("profile", "resume") or {}
    source_links = {
        "resume": settings.get("resume_url", "") or reference_resume.get("source_url", ""),
        "answer_bank": answer_url,
    }
    if len(reference_resume.get("text", "").strip()) < 300:
        raise RuntimeError("Save a readable resume in Settings before using the Chrome queue.")
    if isinstance(max_concurrency, bool) or not isinstance(max_concurrency, int) or not 1 <= max_concurrency <= 10:
        raise ValueError("Choose 1 to 10 concurrent jobs.")
    ids = list(dict.fromkeys(ids))
    def work(role_id, temp):
        # Playwright sync objects must stay on the thread that created them.
        with sync_playwright() as playwright:
            browser, port = _connect_chrome(playwright, store, browser_mode, temp)
            try:
                context = browser.contexts[0]
                role = store.get("role", role_id)
                if not role or not urlsplit(role.get("url", "")).scheme in ("http", "https"):
                    result = {"id": role_id, "status": "invalid role"}
                    if update:
                        update(role_id, "completed", "Invalid role or job URL")
                    return result
                if store.get("applied", role_id):
                    result = {"id": role_id, "status": "already marked applied"}
                    if update:
                        update(role_id, "completed", "Already marked applied")
                    return result
                previous = store.get("application_attempt", role_id) or {}
                if previous.get("status") in ("submit clicked", "submit uncertain"):
                    result = {"id": role_id, "status": "check previous submission"}
                    if update:
                        update(role_id, "completed", "Check previous submission")
                    return result
                def checkpoint(status, detail):
                    store.put("application_attempt", role_id, {
                        "company": role["company"], "title": role["title"],
                        "status": status, "at": time.time(),
                        "resume_version_id": version_id,
                        "resume_path": str(resume_path) if resume_path else "",
                    })
                    if update:
                        update(role_id, "working", detail)
                    if activity:
                        activity(role_id, detail)
                emit("apply", f"Opening {role['company']}: {role['title']}")
                version_id = ""
                resume_path = None
                filled_fields = []
                uploaded_resume = False
                try:
                    checkpoint("opening job", "Opening job in Chrome")
                    page = context.new_page()
                    page.goto(role["url"], wait_until="domcontentloaded", timeout=30000)
                    page.wait_for_timeout(1500)
                    emit("apply", f"{role['company']}: reading job description")
                    checkpoint("reading description", "Reading job description")
                    description = _job_description(role, page)
                    record_diagnostic(role_id, "job_description_read", chars=len(description),
                                      sufficient=len(description) >= MIN_USEFUL_CHARS)
                    from agent.resume_builder import build_resume_for_role
                    emit("apply", f"{role['company']}: tailoring resume and creating PDF")
                    checkpoint("tailoring resume", "Tailoring resume and creating PDF")
                    version = build_resume_for_role(
                        store, role, reference_resume, description=description,
                        evidence_text=career_evidence, regenerate=regenerate_resumes,
                        source_links=source_links,
                        activity=(lambda message: activity(role_id, message)) if activity else None,
                    )
                    version_id = version["id"]
                    resume_path = _save_pdf(role_id, version)
                    record_diagnostic(role_id, "pdf_saved_locally", path=str(resume_path),
                                      pdf_sha256=version.get("pdf_sha256", ""),
                                      measured_score=version.get("match_percent"))
                    emit("apply", f"{role['company']}: {version['match_percent']}% of tracked job requirements "
                                  f"found in the PDF; tailored resume saved to {resume_path}")
                    checkpoint("resume saved", "PDF saved; preparing application form")
                    name = re.compile(r"^apply(?: now| for this job)?$", re.IGNORECASE)
                    apply = page.get_by_role("button", name=name).first
                    if not apply.count():
                        apply = page.get_by_role("link", name=name).first
                    if apply.count() and apply.is_visible():
                        _decline_cookie_consent(page)
                        before = len(context.pages)
                        _visible_click(page, apply, timeout=5000)
                        page.wait_for_timeout(1000)
                        if len(context.pages) > before:
                            page = context.pages[-1]
                            page.wait_for_load_state("domcontentloaded", timeout=15000)
                    insufficient_measurements = len(version.get("requirements", [])) < 3
                    low_coverage = version["match_percent"] < 90 or insufficient_measurements
                    form_result = _complete_form(
                        page, answers, resume_path, settings,
                        auto_submit and not low_coverage, include_details=True)
                    if len(form_result) == 2:  # compatibility with adapters returning only status and pending items
                        status, pending = form_result
                        filled_fields, uploaded_resume = [], False
                    else:
                        status, pending, filled_fields, uploaded_resume = form_result
                    record_diagnostic(role_id, "form_completed", status=status,
                                      pending_count=len(pending), low_coverage=low_coverage,
                                      auto_submit_requested=auto_submit)
                    if low_coverage and status in ("review", "needs review"):
                        if insufficient_measurements:
                            pending.append("Review tailored resume: too few measurable job requirements were found for a reliable coverage score")
                        else:
                            pending.append(f"Review tailored resume: {version['match_percent']}% literal JD phrase overlap was found in the PDF")
                        status = "needs review"
                    if update:
                        update(role_id, "working", "Saving application result")
                    from datetime import UTC, datetime
                    completed_at = datetime.now(UTC).isoformat()
                    queue_record = store.get("application_queue_item", role_id) or {}
                    started_at = queue_record.get("started_at", completed_at)
                    submitted_at = ""
                    submit_clicked_at = (completed_at if status in
                                         ("submitted", "submit clicked", "submit uncertain") else "")
                    if status == "submitted":
                        submitted_at = completed_at
                        store.put("applied", role_id, {"at": completed_at,
                                  "via": "Chrome", "url": page.url,
                                  "resume_version_id": version_id, "resume_path": str(resume_path)})
                    try:
                        page.evaluate("roleId => { document.documentElement.dataset.jobsAgentRole = roleId; }", role_id)
                    except Exception:  # noqa: BLE001 - a submission can close its tab
                        emit("apply", f"{role['company']}: application tab closed after the last action")
                    store.put("application_attempt", role_id, {"status": status,
                        "company": role["company"], "title": role["title"],
                        "pending": pending, "url": page.url, "cdp_port": port,
                        "browser_mode": browser_mode, "at": time.time(),
                        "started_at": started_at, "completed_at": completed_at,
                        "submitted_at": submitted_at, "submit_clicked_at": submit_clicked_at,
                        "filled_fields": filled_fields,
                        "resume_uploaded": uploaded_resume,
                        "resume_version_id": version_id, "resume_path": str(resume_path),
                        "resume_format": "pdf", "match_percent": version["match_percent"],
                        "requirements": version.get("requirements", []),
                        "baseline_percent": version.get("baseline_percent"),
                        "achievable_percent": version.get("achievable_percent"),
                        "tailoring_revisions": version.get("tailoring_revisions", 0),
                        "tailoring_stop_reason": version.get("tailoring_stop_reason", ""),
                        "unsupported_requirements": version.get("unsupported_requirements", []),
                        "supported_missing": version.get("supported_missing", []),
                        "unresolved_supported": version.get("unresolved_supported", []),
                        "pdf_lost_requirements": version.get("pdf_lost_requirements", []),
                        "missing_requirements": version.get("missing_requirements", []),
                        "pdf_match_percent": version.get("pdf_match_percent")})
                    result = {"id": role_id, "status": status, "pending": pending}
                    if activity:
                        activity(role_id, f"Application form result: {status}")
                    if update:
                        update(role_id, "completed", status)
                    emit("apply", f"{role['company']}: {status}; tab left open")
                except Exception as error:  # noqa: BLE001 - one site must not stop the queue
                    record_diagnostic(role_id, "application_failed",
                                      error_type=type(error).__name__,
                                      location="resume_or_form")
                    reason = str(error)[:300] or type(error).__name__
                    status = "error"
                    from datetime import UTC, datetime
                    completed_at = datetime.now(UTC).isoformat()
                    queue_record = store.get("application_queue_item", role_id) or {}
                    store.put("application_attempt", role_id, {"status": status,
                        "company": role["company"], "title": role["title"], "url": role.get("url", ""),
                        "error": reason, "at": time.time(),
                        "started_at": queue_record.get("started_at", completed_at),
                        "completed_at": completed_at, "submitted_at": "",
                        "filled_fields": filled_fields, "resume_uploaded": uploaded_resume,
                        "browser_mode": browser_mode,
                        "resume_version_id": version_id,
                        "resume_path": str(resume_path) if resume_path else "",
                        "resume_format": "pdf"})
                    result = {"id": role_id, "status": status, "error": reason}
                    if activity:
                        activity(role_id, f"Stopped: {reason}")
                    if update:
                        update(role_id, "completed", "Error: " + reason)
                    emit("apply", f"{role['company']}: could not prepare form — {reason}")

                return result
            finally:
                browser.close()

    with tempfile.TemporaryDirectory(prefix="jobs-apply-") as temp:
        # Start or attach once before workers connect, avoiding profile launch races.
        with sync_playwright() as playwright:
            browser, _ = _connect_chrome(playwright, store, browser_mode, temp)
            browser.close()
        emit("apply", "Connected to signed-in Chrome" if browser_mode == "personal"
             else "Connected to isolated Chrome")
        emit("apply", f"Processing up to {max_concurrency} jobs at once")
        results_by_id = {}
        with ThreadPoolExecutor(max_workers=max_concurrency, thread_name_prefix="application") as pool:
            futures = {pool.submit(work, role_id, temp): role_id for role_id in ids}
            for future in as_completed(futures):
                role_id = futures[future]
                try:
                    results_by_id[role_id] = future.result()
                except Exception as error:
                    record_diagnostic(role_id, "application_failed",
                                      error_type=type(error).__name__,
                                      location="worker")
                    reason = str(error)[:300] or type(error).__name__
                    results_by_id[role_id] = {"id": role_id, "status": "error", "error": reason}
                    if update:
                        update(role_id, "completed", "Error: " + reason)
                    emit("apply", f"{role_id}: worker failed — {reason}")
        results = [results_by_id[role_id] for role_id in ids]
        return {"applications": results, "review_tabs": sum(r["status"] in
                ("opened", "review", "needs answers", "needs review", "submit clicked", "submit uncertain") for r in results)}

def submit_prepared(store, role_id: str) -> dict:
    """Click one unambiguous final submit control in the reviewed Chrome tab."""
    settings = store.get("application_settings", "current") or {}
    if settings.get("allow_confirmed_submit") is not True:
        raise ValueError("Enable confirmed submission in Settings first.")
    attempt = store.get("application_attempt", role_id) or {}
    if attempt.get("status") != "review" or attempt.get("pending"):
        raise ValueError("Prepare and review a complete form for this role first.")
    port = attempt.get("cdp_port")
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("The prepared Chrome session is unavailable; prepare this role again.")
    endpoint = f"http://127.0.0.1:{port}"
    if attempt.get("browser_mode") == "personal":
        personal = _debug_endpoint(PERSONAL_CHROME_PROFILE)
        if not personal or personal[1] != port:
            raise ValueError("The signed-in Chrome session changed; prepare this role again.")
        endpoint = personal[0]
    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(endpoint)
        try:
            pages = [page for context in browser.contexts for page in context.pages
                     if page.url == attempt.get("url") and page.evaluate(
                         "() => document.documentElement.dataset.jobsAgentRole || ''") == role_id]
            if len(pages) != 1:
                raise ValueError("The reviewed application tab changed or is missing; prepare it again.")
            page = pages[0]
            controls = page.locator("button[type=submit], input[type=submit]")
            candidates = [controls.nth(i) for i in range(controls.count())
                          if controls.nth(i).is_visible() and controls.nth(i).is_enabled()
                          and re.fullmatch(r"submit(?: application)?",
                                           controls.nth(i).evaluate("e => (e.value || e.innerText || '').trim()"), re.IGNORECASE)]
            if len(candidates) != 1:
                raise ValueError("The final submit control is unclear; submit this form manually.")
            if not candidates[0].evaluate("element => element.form?.checkValidity() ?? true"):
                raise ValueError("The form has required fields to complete before submission.")
            store.put("application_attempt", role_id, {
                **{key: value for key, value in attempt.items() if key not in ("kind", "id")},
                "status": "submitting", "submit_requested_at": time.time(),
            })
            _visible_click(page, candidates[0], timeout=10000)
            from datetime import UTC, datetime
            submit_clicked_at = datetime.now(UTC).isoformat()
            store.put("application_attempt", role_id, {
                **{key: value for key, value in attempt.items() if key not in ("kind", "id")},
                "status": "submit clicked", "submit_clicked_at": submit_clicked_at,
            })
            _update_latest_application_history(store, role_id, {
                "application_status": "submit clicked",
                "submit_clicked_at": submit_clicked_at,
            })
            return {"ok": True, "message": "Submit was clicked. Check the browser for confirmation."}
        finally:
            browser.close()
