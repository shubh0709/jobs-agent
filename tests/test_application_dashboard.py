"""Dashboard controls for sources, company state, and search timestamps."""

import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

from agent.apply_browser import (
    _complete_form,
    prepare_selected,
    submit_prepared,
)
from agent.careers import managed_companies
from agent.latex_reference import reference
from agent.latex_resume import ResumeCoverageGap
from tests.test_dashboard import call, signed_in

pytest_plugins = ("tests.test_dashboard",)


def test_company_pause_survives_the_seed_list(store):
    payload = {"name": "Acme", "tier": "A", "active": True}
    response = call(store, "POST", "/api/company", json.dumps(payload), cookie=signed_in())
    assert response["statusCode"] == 200
    response = call(store, "POST", "/api/company/active", json.dumps({"key": "acme", "active": False}), cookie=signed_in())
    assert response["statusCode"] == 200
    assert managed_companies(store, [payload | {"key": "acme"}]) == []
    companies = json.loads(call(store, "GET", "/api/companies", cookie=signed_in())["body"])
    assert companies["companies"][0]["active"] is False










def test_concurrent_job_setting_defaults_to_three_and_validates_range(store):
    def settings():
        return json.loads(call(store, "GET", "/api/application-settings", cookie=signed_in())["body"])
    assert settings()["max_concurrent_jobs"] == 3
    saved = call(store, "POST", "/api/application-settings",
                 json.dumps({"max_concurrent_jobs": 5}), cookie=signed_in())
    assert saved["statusCode"] == 200
    assert settings()["max_concurrent_jobs"] == 5
    for bad in (0, 11, True, "3", 2.5):
        rejected = call(store, "POST", "/api/application-settings",
                        json.dumps({"max_concurrent_jobs": bad}), cookie=signed_in())
        assert rejected["statusCode"] == 400
    assert settings()["max_concurrent_jobs"] == 5


















def test_resume_gap_blocks_only_that_role_and_queue_continues(store, monkeypatch, tmp_path):
    latex = "\\documentclass{article}\n\\begin{document}\n" + "Java API services. " * 30 + "\\end{document}"
    store.put("profile", "resume", reference(latex))
    store.put("application_answers", "current", {"text": "Q001 | Work authorization\nAnswer: Yes"})
    for role_id in ("r1", "r2", "r3"):
        store.put("role", role_id, {"company": role_id, "title": "Engineer",
                                    "url": f"https://example.com/{role_id}"})
    page = Mock(url="https://example.com/apply")
    page.get_by_role.return_value.first.count.return_value = 0
    context = SimpleNamespace(new_page=Mock(return_value=page), pages=[page])
    browser = SimpleNamespace(contexts=[context], close=Mock())
    monkeypatch.setattr("agent.apply_browser.sync_playwright", lambda: nullcontext(object()))
    monkeypatch.setattr("agent.apply_browser._connect_chrome", lambda *args: (browser, 12345))
    monkeypatch.setattr("agent.apply_browser._job_description", lambda *args: "Java API services. " * 30)
    build = Mock(side_effect=[ResumeCoverageGap(67, ["SQL"]),
                              {"id": "r2:version", "match_percent": 100},
                              {"id": "r3:version", "match_percent": 67}])
    monkeypatch.setattr("agent.latex_resume.create_for_role", build)
    monkeypatch.setattr("agent.apply_browser._save_pdf", lambda *args: tmp_path / "r2.pdf")
    fill = Mock(return_value=("needs review", []))
    monkeypatch.setattr("agent.apply_browser._complete_form", fill)
    result = prepare_selected({}, store, ["r1", "r2", "r3"], lambda *_: None,
                              max_concurrency=1, auto_submit=True)
    assert [item["status"] for item in result["applications"]] == ["resume gap", "needs review", "needs review"]
    assert store.get("application_attempt", "r1")["match_percent"] == 67
    assert store.get("application_attempt", "r2")["match_percent"] == 100
    assert store.get("application_attempt", "r3")["match_percent"] == 67
    assert "67% literal JD phrase overlap" in store.get("application_attempt", "r3")["pending"][0]
    assert fill.call_args_list[0].args[-1] is True
    assert fill.call_args_list[1].args[-1] is False


def test_resume_is_generated_with_no_answer_bank(store, monkeypatch, tmp_path):
    latex = "\\documentclass{article}\n\\begin{document}\n" + "Java API services. " * 30 + "\\end{document}"
    store.put("profile", "resume", reference(latex))
    store.put("role", "r1", {"company": "Acme", "title": "Engineer",
                                   "url": "https://example.com/r1"})
    page = Mock(url="https://example.com/apply")
    page.get_by_role.return_value.first.count.return_value = 0
    context = SimpleNamespace(new_page=Mock(return_value=page), pages=[page])
    browser = SimpleNamespace(contexts=[context], close=Mock())
    monkeypatch.setattr("agent.apply_browser.sync_playwright", lambda: nullcontext(object()))
    monkeypatch.setattr("agent.apply_browser._connect_chrome", lambda *args: (browser, 12345))
    monkeypatch.setattr("agent.apply_browser._job_description", lambda *args: "Java API services. " * 30)
    build = Mock(return_value={"id": "r1:version", "match_percent": 67})
    monkeypatch.setattr("agent.latex_resume.create_for_role", build)
    monkeypatch.setattr("agent.apply_browser._save_pdf", lambda *args: tmp_path / "r1.pdf")
    fill = Mock(return_value=("needs answers", ["Work authorization"]))
    monkeypatch.setattr("agent.apply_browser._complete_form", fill)

    result = prepare_selected({}, store, ["r1"], lambda *_: None, max_concurrency=1)
    assert result["applications"][0]["status"] == "needs answers"
    assert build.call_args.kwargs["evidence_text"] == ""
    assert fill.call_args.args[1] == {}










def test_automatic_queue_stops_without_tailored_pdf_upload(monkeypatch):
    monkeypatch.setattr("agent.apply_browser._fill", Mock(return_value=([], 3, False)))
    monkeypatch.setattr("agent.apply_browser._final_submit", Mock(return_value=object()))
    submit = Mock()
    monkeypatch.setattr("agent.apply_browser._submit_and_check", submit)
    assert _complete_form(Mock(), {}, None, {}, True) == (
        "needs review", ["Confirm the tailored PDF is attached"])
    submit.assert_not_called()






def test_confirmed_submission_clicks_once_and_blocks_repeat(store, monkeypatch):
    store.put("application_settings", "current", {"allow_confirmed_submit": True})
    store.put("application_attempt", "r1", {"status": "review", "pending": [],
              "cdp_port": 12345, "url": "https://example.com/apply"})
    control = Mock()
    control.is_visible.return_value = control.is_enabled.return_value = True
    control.evaluate.side_effect = ["Submit application", True]
    controls = Mock()
    controls.count.return_value = 1
    controls.nth.return_value = control
    page = Mock(url="https://example.com/apply")
    page.evaluate.return_value = "r1"
    page.locator.return_value = controls
    browser = SimpleNamespace(contexts=[SimpleNamespace(pages=[page])], close=Mock())
    monkeypatch.setattr("agent.apply_browser.sync_playwright", lambda: nullcontext(
        SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=lambda _: browser))))
    assert submit_prepared(store, "r1")["ok"] is True
    control.click.assert_called_once()
    assert store.get("application_attempt", "r1")["status"] == "submit clicked"
    try:
        submit_prepared(store, "r1")
        assert False, "A second submission must be blocked"
    except ValueError as error:
        assert "complete form" in str(error)




