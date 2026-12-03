"""Opt-in Playwright journey against a real job site and the signed-in Codex CLI.

This test can submit a real job application. It is skipped unless its explicit live
configuration and submission acknowledgement are present.
"""

import base64
import os
import shutil
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from agent.apply_browser import personal_chrome_ready
from agent.resume_files import parse_resume
from agent.store import SqlStore
from scripts.local import LiveRun, LocalTasks, make_handler


SUBMISSION_ACK = "I understand this can submit a real job application"
SYSTEM_CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
LIVE_ENABLED = os.getenv("JOBS_AGENT_LIVE_TEST") == "1"
LIVE_SUBMIT_ACK = os.getenv("JOBS_AGENT_LIVE_SUBMIT", "")
pytestmark = pytest.mark.skipif(
    not LIVE_ENABLED or LIVE_SUBMIT_ACK != SUBMISSION_ACK,
    reason="Set the live job, resume, and submission acknowledgement variables to run this real application flow.",
)


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        pytest.fail(f"{name} must be set for the live application flow")
    return value


def test_selected_job_is_tailored_and_submitted_live(tmp_path, monkeypatch):
    """Select a configured real job, call Codex, tailor the PDF, and submit in Chrome."""
    job_url = _required("JOBS_AGENT_LIVE_JOB_URL")
    company = _required("JOBS_AGENT_LIVE_JOB_COMPANY")
    title = _required("JOBS_AGENT_LIVE_JOB_TITLE")
    resume_path = Path(_required("JOBS_AGENT_LIVE_RESUME_PATH")).expanduser().resolve()
    if not resume_path.is_file():
        pytest.fail(f"Resume file does not exist: {resume_path}")
    if not shutil.which("codex"):
        pytest.fail("Codex CLI is required; install it and sign in with `codex login`.")
    resume_bytes = resume_path.read_bytes()
    resume_text, _ = parse_resume(resume_path.name, base64.b64encode(resume_bytes).decode("ascii"))
    store = SqlStore(str(tmp_path / "live-application.sqlite"))
    import agent.apply_browser
    import agent.resume_diagnostics

    monkeypatch.setattr(agent.apply_browser, "RESUME_DIR", tmp_path / "application-resumes")
    monkeypatch.setattr(agent.resume_diagnostics, "LOG_PATH", tmp_path / "resume-tailoring.jsonl")
    browser_mode = os.getenv("JOBS_AGENT_LIVE_BROWSER_MODE", "isolated").strip().lower()
    if browser_mode not in ("isolated", "personal"):
        pytest.fail("JOBS_AGENT_LIVE_BROWSER_MODE must be 'isolated' or 'personal'.")
    if browser_mode == "personal" and not personal_chrome_ready():
        pytest.fail("Signed-in Chrome must be running with remote debugging enabled.")
    if browser_mode == "isolated":
        profile = Path(os.getenv("JOBS_AGENT_LIVE_CHROME_PROFILE_PATH", "data/chrome-profile")).expanduser().resolve()
        monkeypatch.setattr(agent.apply_browser, "_isolated_profile", lambda _store, _temp: profile)
    role_id = os.getenv("JOBS_AGENT_LIVE_ROLE_ID", "live-playwright-application").strip()
    job_system = os.getenv("JOBS_AGENT_LIVE_JOB_SYSTEM", "").strip().lower()
    store.put("profile", "resume", {"text": resume_text, "filename": resume_path.name})
    store.put("application_settings", "current", {
        "name": os.getenv("JOBS_AGENT_LIVE_APPLICANT_NAME", ""),
        "email": os.getenv("JOBS_AGENT_LIVE_APPLICANT_EMAIL", ""),
        "phone": os.getenv("JOBS_AGENT_LIVE_APPLICANT_PHONE", ""),
        "linkedin_url": os.getenv("JOBS_AGENT_LIVE_LINKEDIN", ""),
        "portfolio_url": os.getenv("JOBS_AGENT_LIVE_PORTFOLIO", ""),
        "github_url": os.getenv("JOBS_AGENT_LIVE_GITHUB", ""),
        "allow_confirmed_submit": True,
        "max_concurrent_jobs": 1,
    })
    answer_bank_path = os.getenv("JOBS_AGENT_LIVE_ANSWER_BANK_PATH", "").strip()
    if answer_bank_path:
        answers = Path(answer_bank_path).expanduser().resolve()
        if not answers.is_file():
            pytest.fail(f"Answer bank file does not exist: {answers}")
        store.put("application_answers", "current", {
            "text": answers.read_text(encoding="utf-8"),
            "filename": answers.name,
        })
    store.put("role", role_id, {
        "company": company,
        "title": title,
        "url": job_url,
        "system": job_system,
        "location": "",
        "last_seen": "",
        "first_seen_at": "",
    })

    env = {"LOCAL_MODE": "1", "DASHBOARD_SECRET": "live-playwright", "DAILY_FUNCTION": "local"}
    refresh_run = LiveRun()
    apply_run = LiveRun()
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        make_handler(env, store, LocalTasks(env, store, refresh_run), refresh_run, apply_run),
    )
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    try:
        with sync_playwright() as playwright:
            chrome = os.getenv("PLAYWRIGHT_CHROME_PATH")
            if not chrome and SYSTEM_CHROME.exists():
                chrome = str(SYSTEM_CHROME)
            browser = playwright.chromium.launch(headless=True, **({"executable_path": chrome} if chrome else {}))
            page = browser.new_page()
            page.set_default_timeout(10000)
            page.goto(f"http://127.0.0.1:{server.server_address[1]}")
            page.wait_for_function(
                "document.querySelector('#date')?.textContent?.startsWith('Company websites last checked')"
            )
            page.get_by_role("button", name="Roles", exact=True).click()
            page.get_by_placeholder("Search company or title").fill(title)
            card = page.locator(".card").filter(has_text=company).filter(has_text=title).first
            card.get_by_role("checkbox").check()

            page.get_by_label("Submit complete applications automatically").check()
            browser_label = "My signed-in Chrome" if browser_mode == "personal" else "Isolated Chrome"
            page.locator("select").filter(has_text=browser_label).select_option(browser_mode)
            page.get_by_role("button", name="Start Chrome application queue").click()
            deadline = time.monotonic() + 900
            terminal = {"submitted", "review", "needs answers", "needs review", "opened",
                        "submit clicked", "submit uncertain", "error", "invalid role",
                        "already marked applied", "check previous submission"}
            while time.monotonic() < deadline:
                snapshot = page.request.get(
                    f"http://127.0.0.1:{server.server_address[1]}/api/application-activity"
                ).json()
                queued = next((item for item in snapshot["run"]["items"]
                               if item.get("id") == role_id), None)
                attempt_state = next((item for item in snapshot["attempts"]
                                      if item.get("id") == role_id), None)
                if (queued and queued.get("status") == "done" and attempt_state
                        and attempt_state.get("status") in terminal):
                    break
                if (snapshot["run"].get("status") == "error" and queued
                        and queued.get("status") in ("queued", "stopped")):
                    raise AssertionError(
                        f"Application queue failed: {snapshot['run'].get('error')}; "
                        f"queue={queued}; attempt={attempt_state}"
                    )
                page.wait_for_timeout(2000)
            else:
                raise AssertionError(
                    f"Application did not finish in 15 minutes; queue={queued}; attempt={attempt_state}"
                )
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2)

    attempt = store.get("application_attempt", role_id) or {}
    version_id = attempt.get("resume_version_id", "")
    version = store.get("resume_version", version_id) if version_id else None
    assert version, f"No tailored resume version was saved; application attempt: {attempt}"
    assert version.get("requirements"), "The real JD requirement extraction did not produce requirements."
    assert version.get("baseline_percent", 100) < 90, (
        "The selected job did not have the expected JD mismatch; choose a role whose tracked "
        "requirements are below 90% in the reference resume."
    )
    assert attempt.get("resume_uploaded") is True, f"Tailored resume was not attached: {attempt}"
    assert attempt.get("status") == "submitted", f"Live application was not confirmed submitted: {attempt}"
    assert store.get("applied", role_id), "The app did not record the confirmed application receipt."
