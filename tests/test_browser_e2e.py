"""Browser journeys through the real local HTTP server and a temporary database."""

import os
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from agent.store import SqlStore
from scripts.local import LiveRun, LocalTasks, make_handler

SYSTEM_CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


@pytest.fixture
def app(tmp_path):
    store = SqlStore(str(tmp_path / "jobs.sqlite"))
    env = {"LOCAL_MODE": "1", "DASHBOARD_SECRET": "test-secret", "DAILY_FUNCTION": "local"}
    live = LiveRun()
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), make_handler(env, store, LocalTasks(env, store, live), live)
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", store
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.fixture
def page(app):
    with sync_playwright() as playwright:
        chrome = os.getenv("PLAYWRIGHT_CHROME_PATH")
        if not chrome and SYSTEM_CHROME.exists():
            chrome = str(SYSTEM_CHROME)
        launch = {"executable_path": chrome} if chrome else {}
        browser = playwright.chromium.launch(headless=True, **launch)
        page = browser.new_page()
        page.set_default_timeout(5000)
        page.goto(app[0])
        page.wait_for_function(
            "document.querySelector('#date')?.textContent?.startsWith('Company websites last checked')"
        )
        try:
            yield page
        finally:
            browser.close()


def test_company_can_be_added_paused_and_resumed(app, page):
    page.get_by_role("button", name="Companies").click()
    page.get_by_placeholder("Company name").fill("Acme E2E")
    page.get_by_placeholder("Careers URL (optional)").fill("https://acme.example/jobs")
    with page.expect_response("**/api/company") as response:
        page.get_by_role("button", name="Add company").click()
    assert response.value.status == 200, response.value.text()
    card = page.locator(".card", has_text="Acme E2E")
    card.get_by_role("button", name="Pause search").click()
    card.get_by_role("button", name="Resume search").wait_for()
    assert app[1].get("company", "acmee2e")["active"] is False
    card.get_by_role("button", name="Resume search").click()
    card.get_by_role("button", name="Pause search").wait_for()
    assert app[1].get("company", "acmee2e")["active"] is True


def test_dashboard_only_exposes_the_company_application_flow(app, page):
    assert page.locator("#nav button").all_text_contents() == [
        "Roles", "Application activity", "Companies", "Settings"
    ]
    assert page.request.get(app[0] + "/api/data").status == 404
    assert page.request.get(app[0] + "/api/calls").status == 404


def test_profile_settings_survive_reload(app, page):
    page.get_by_role("button", name="Settings", exact=True).click()
    page.get_by_text("No resume uploaded yet.").wait_for()
    page.get_by_placeholder("Full name").fill("Asha Tester")
    page.get_by_placeholder("Email", exact=True).fill("asha@example.com")
    with page.expect_response(
        lambda r: r.url.endswith("/api/application-settings") and r.request.method == "POST"
    ) as response:
        page.get_by_role("button", name="Save settings", exact=True).click()
    assert response.value.status == 200
    page.reload()
    page.wait_for_function(
        "document.querySelector('#date')?.textContent?.startsWith('Company websites last checked')"
    )
    page.get_by_role("button", name="Settings", exact=True).click()
    page.get_by_text("No resume uploaded yet.").wait_for()
    assert page.get_by_placeholder("Full name").input_value() == "Asha Tester"
    assert app[1].get("application_settings", "current")["email"] == "asha@example.com"


def test_role_search_filters_real_server_results(app, page):
    app[1].put("role", "r-e2e", {"company": "Acme", "title": "Backend Engineer",
                                "url": "https://acme.example/jobs/1", "location": "Pune",
                                "last_seen": "2026-12-02", "first_seen_at": "2026-12-02"})
    page.reload()
    page.wait_for_function(
        "document.querySelector('#date')?.textContent?.startsWith('Company websites last checked')"
    )
    page.get_by_role("button", name="Roles", exact=True).click()
    page.get_by_placeholder("Search company or title").fill("Backend Engineer")
    card = page.locator(".card", has_text="Backend Engineer").first
    card.get_by_text("Backend Engineer").wait_for()
    assert card.get_by_role("link", name="Open job").get_attribute("href") == "https://acme.example/jobs/1"
    page.get_by_placeholder("Search company or title").fill("No matching job")
    page.get_by_text("0 roles").wait_for()


def test_applied_status_is_durable(app, page):
    app[1].put("role", "r-applied", {"company": "Acme", "title": "Platform Engineer",
                                    "url": "https://acme.example/jobs/2", "location": "Remote",
                                    "last_seen": "2026-12-02", "first_seen_at": "2026-12-02"})
    app[1].put("resume_version", "r-applied:v1", {"role_id": "r-applied",
                                                   "pdf_base64": "JVBERi0xLjQ="})
    app[1].put("application_attempt", "r-applied", {"resume_version_id": "r-applied:v1"})
    page.reload()
    page.wait_for_function(
        "document.querySelector('#date')?.textContent?.startsWith('Company websites last checked')"
    )
    page.get_by_text("Platform Engineer").wait_for()
    page.locator("select").filter(has_text="I applied…").first.select_option("direct")
    page.get_by_text("Application tracked").wait_for()
    assert app[1].get("applied", "r-applied")["via"] == "direct"
    page.reload()
    page.wait_for_function(
        "document.querySelector('#date')?.textContent?.startsWith('Company websites last checked')"
    )
    page.get_by_text("Hide ones I applied to").click()
    page.get_by_text("Applied", exact=True).wait_for()


def test_activity_stream_has_one_copy_button_for_all_events(app, page):
    app[1].put("application_queue_item", "r-copy", {
        "company": "Hevo Data", "title": "Data Engineer", "status": "stopped",
        "activity": [
            {"at": "2026-12-03T05:42:10+00:00", "message": "Reading job description"},
            {"at": "2026-12-03T05:42:12+00:00", "message": "Tailoring resume and creating PDF"},
        ],
    })
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    page.get_by_role("button", name="Application activity", exact=True).click()
    entries = page.locator(".codex-entry")
    page.get_by_text("Tailoring resume and creating PDF").wait_for()
    assert entries.count() == 2
    assert page.locator(".codex-entry button").count() == 0
    page.get_by_role("button", name="Copy all activity").click()
    copied = page.evaluate("navigator.clipboard.readText()")
    assert "Tailoring resume and creating PDF" in copied
    assert "Reading job description" in copied
    assert copied.index("Tailoring resume and creating PDF") < copied.index("Reading job description")
