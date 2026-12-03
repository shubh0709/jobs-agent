"""Reference LaTeX and per-role resume records."""

import base64
import json

import pytest

from agent.latex_reference import reference
from agent.latex_resume import (
    classify_requirements,
    compile_with_mcp,
    create_for_role,
)
from tests.test_dashboard import call, signed_in

pytest_plugins = ("tests.test_dashboard",)

LATEX = ("\\documentclass{article}\n\\begin{document}\n"
         + "Built Java services and API integrations for production teams. " * 12
         + "\\end{document}\n")
DESCRIPTION = "Backend engineer working with Java services and API integrations. " * 12
REQUIREMENTS = ["Java", "API", "integrations"]


def test_requirements_are_split_by_factual_evidence():
    report = classify_requirements(
        ["Java", "Kubernetes", "SQL"],
        "Built Java services for production teams. " * 12,
        "Deployed Kubernetes workloads for customers. " * 12,
    )
    assert report["baseline_percent"] == 33
    assert report["achievable_percent"] == 67
    assert report["already_present"] == ["Java"]
    assert report["supported_missing"][0]["requirement"] == "Kubernetes"
    assert "Deployed Kubernetes" in report["supported_missing"][0]["evidence"]
    assert report["unsupported"] == ["SQL"]


def test_negative_answer_does_not_count_as_support():
    report = classify_requirements(["Java", "Kubernetes", "SQL"],
                                   "Built Java services for production teams. " * 12,
                                   "No Kubernetes experience. Built SQL queries for analytics.")
    assert report["supported_missing"][0]["requirement"] == "SQL"
    assert report["unsupported"] == ["Kubernetes"]


def test_stale_stored_resume_text_is_not_used_as_evidence(store):
    role = {"id": "role:stale", "title": "Backend Engineer", "company": "Acme"}
    stale = reference(LATEX)
    stale["text"] += " SQL experience."

    class Model:
        def invoke(self, messages):
            return type("Reply", (), {"content": LATEX})()

    result = create_for_role({}, store, role, stale, model=Model(),
                             compiler=lambda _: b"%PDF-1.4\nexample",
                             description=DESCRIPTION, requirements=["Java", "API", "SQL"],
                             pdf_text=lambda _: reference(LATEX)["text"])
    assert result["baseline_percent"] == 67
    assert result["unsupported_requirements"] == ["SQL"]


def test_unsupported_requirements_are_not_sent_as_supported(store):
    role = {"id": "role:evidence", "title": "Backend Engineer", "company": "Acme"}
    base = LATEX.replace("API integrations", "software integrations")
    class Model:
        def invoke(self, messages):
            prompt = messages[1].content
            assert "SUPPORTED GAPS TO ADD" in prompt
            assert "API" in prompt.split("SUPPORTED GAPS TO ADD", 1)[1].split("UNSUPPORTED", 1)[0]
            assert "SQL" not in prompt.split(
                "SUPPORTED GAPS TO ADD", 1)[1].split("UNSUPPORTED", 1)[0]
            return type("Reply", (), {"content": LATEX})()
    result = create_for_role({}, store, role, reference(base), model=Model(),
                             compiler=lambda _: b"%PDF-1.4\nexample",
                             description=DESCRIPTION, requirements=["Java", "API", "SQL"],
                             evidence_text="Built API integrations for production teams.",
                             pdf_text=lambda _: reference(LATEX)["text"])
    assert result["achievable_percent"] == 67
    assert result["unsupported_requirements"] == ["SQL"]


def test_regeneration_retries_a_cached_low_coverage_pdf(store):
    role = {"id": "role:retry", "title": "Backend Engineer", "company": "Acme"}
    base = LATEX.replace("API integrations", "software integrations")
    class Model:
        calls = 0
        improved = False
        def invoke(self, messages):
            self.calls += 1
            return type("Reply", (), {"content": LATEX if self.improved else base})()
    model = Model()
    kwargs = {"model": model, "compiler": lambda _: b"%PDF-1.4\nexample",
              "description": DESCRIPTION, "requirements": REQUIREMENTS,
              "evidence_text": "Built API integrations for production teams.",
              "pdf_text": lambda _: reference(LATEX if model.improved else base)["text"]}
    first = create_for_role({}, store, role, reference(base), **kwargs)
    assert first["match_percent"] == 67
    no_change = create_for_role({}, store, role, reference(base), regenerate=True,
                                **{**kwargs, "compiler": lambda _: pytest.fail("PDF must be reused")})
    assert no_change["pdf_sha256"] == first["pdf_sha256"]
    model.improved = True
    assert create_for_role({}, store, role, reference(base), **kwargs)["match_percent"] == 67
    retried = create_for_role({}, store, role, reference(base), regenerate=True, **kwargs)
    assert retried["match_percent"] == 100
    assert model.calls == 7


def test_pdf_verification_reports_lost_terms(store):
    role = {"id": "role:pdf", "title": "Backend Engineer", "company": "Acme"}
    base = LATEX.replace("API integrations", "software integrations")
    class Model:
        def invoke(self, messages):
            return type("Reply", (), {"content": LATEX})()
    result = create_for_role({}, store, role, reference(base), model=Model(),
                             compiler=lambda _: b"%PDF-1.4\nexample",
                             description=DESCRIPTION, requirements=REQUIREMENTS,
                             evidence_text="Built API integrations for production teams.",
                             pdf_text=lambda _: reference(base)["text"])
    assert result["draft_match_percent"] == 100
    assert result["pdf_match_percent"] == 67
    assert result["pdf_lost_requirements"] == ["API"]


def test_failed_regeneration_keeps_previous_verified_pdf(store):
    role = {"id": "role:atomic", "title": "Backend Engineer", "company": "Acme"}
    base = LATEX.replace("API integrations", "software integrations")
    class Model:
        improved = False
        def invoke(self, messages):
            return type("Reply", (), {"content": LATEX if self.improved else base})()
    model = Model()
    inputs = {"model": model, "description": DESCRIPTION, "requirements": REQUIREMENTS,
              "evidence_text": "Built API integrations for production teams.",
              "pdf_text": lambda _: reference(base)["text"]}
    original = create_for_role({}, store, role, reference(base),
                               compiler=lambda _: b"%PDF-1.4\noriginal", **inputs)
    model.improved = True
    with pytest.raises(RuntimeError, match="compiler failed"):
        create_for_role({}, store, role, reference(base), regenerate=True,
                        compiler=lambda _: (_ for _ in ()).throw(RuntimeError("compiler failed")),
                        **inputs)
    saved = store.get("resume_version", original["id"])
    assert saved["pdf_sha256"] == original["pdf_sha256"]
    assert saved["latex"] == original["latex"]


class FakeModel:
    def __init__(self):
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        assert "Backend Engineer" in messages[1].content
        return type("Reply", (), {"content": LATEX.replace("Java services", "Java backend services")})()










def test_resume_revisions_continue_until_ninety_percent(store):
    role = {"id": "role:123", "title": "Backend Engineer", "company": "Acme"}
    base = LATEX.replace("API integrations", "software integrations")
    drafts = [base, LATEX]
    class Model:
        calls = 0
        def invoke(self, messages):
            result = drafts[self.calls]
            self.calls += 1
            return type("Reply", (), {"content": result})()
    model = Model()
    scores = []
    result = create_for_role({}, store, role, reference(base), model=model,
                             compiler=lambda source: b"%PDF-1.4\nexample",
                             description=DESCRIPTION, requirements=REQUIREMENTS,
                             pdf_text=lambda _: reference(LATEX)["text"],
                             evidence_text="Built API integrations for production teams.",
                             progress=lambda revision, score, missing: scores.append(score))
    assert model.calls == 2
    assert scores == [67, 100]
    assert result["match_percent"] == 100
    assert result["revisions"] == 2


def test_best_supported_revision_is_saved_when_ninety_percent_is_unreachable(store):
    role = {"id": "role:gap", "title": "Backend Engineer", "company": "Acme"}
    draft = LATEX.replace("Java services", "Java backend services")
    class Model:
        calls = 0
        def invoke(self, messages):
            self.calls += 1
            return type("Reply", (), {"content": draft})()
    model = Model()
    requirements = ["Java", "API", "SQL"]
    result = create_for_role({}, store, role, reference(LATEX), model=model,
                             compiler=lambda source: b"%PDF-1.4\nexample",
                             description=DESCRIPTION, requirements=requirements,
                             pdf_text=lambda _: reference(draft)["text"])
    assert model.calls == 1
    assert result["status"] == "ready"
    assert result["match_percent"] == 67
    assert result["latex"] == draft.strip()
    assert result["missing_requirements"] == ["SQL"]
    assert result["pdf_base64"]
    assert create_for_role({}, store, role, reference(LATEX), model=model,
                           compiler=lambda _: pytest.fail("PDF should be reused"),
                           description=DESCRIPTION, requirements=requirements)["id"] == result["id"]
    assert model.calls == 1


def test_equal_phrase_score_keeps_a_valid_role_specific_rewrite(store, monkeypatch, tmp_path):
    from agent import resume_diagnostics
    log = tmp_path / "resume-tailoring.jsonl"
    monkeypatch.setattr(resume_diagnostics, "LOG_PATH", log)
    role = {"id": "role:equal", "title": "Backend Engineer", "company": "Acme"}
    draft = LATEX.replace("Java services", "Java backend services")

    class Model:
        def invoke(self, messages):
            assert "JOB DESCRIPTION" in messages[1].content
            return type("Reply", (), {"content": draft})()

    result = create_for_role({}, store, role, reference(LATEX), model=Model(),
                             compiler=lambda _: b"%PDF-1.4\nexample",
                             description=DESCRIPTION, requirements=["Java", "API", "SQL"],
                             pdf_text=lambda _: reference(draft)["text"])
    assert result["latex"] == draft.strip()
    assert result["match_percent"] == 67
    events = [json.loads(line) for line in log.read_text().splitlines()]
    assert any(event["stage"] == "revision_selected" and
               event["reason"] == "valid_tailoring" for event in events)
    assert any(event["stage"] == "version_saved" and event["pdf_score"] == 67
               for event in events)
    assert "Built Java services" not in log.read_text()


def test_repeated_unsupported_claims_keep_the_last_valid_draft(store):
    role = {"id": "role:rejected", "title": "Backend Engineer", "company": "Acme"}
    base = LATEX.replace("API integrations", "software integrations")
    draft = LATEX.replace("Java services", "Java backend services")
    class Model:
        calls = 0
        def invoke(self, messages):
            self.calls += 1
            value = draft if self.calls == 1 else draft.replace(
                "\\end{document}", "Claimed 999 users.\\end{document}")
            return type("Reply", (), {"content": value})()
    model = Model()
    result = create_for_role({}, store, role, reference(base), model=model,
                             compiler=lambda source: b"%PDF-1.4\nexample",
                             description=DESCRIPTION, requirements=["Java", "API", "SQL"],
                             evidence_text="Built API integrations for production teams. Built SQL queries for analytics.",
                             pdf_text=lambda _: reference(draft)["text"])
    assert model.calls == 3
    assert result["latex"] == draft.strip()
    assert result["match_percent"] == 67














def test_invalid_draft_is_retried_without_saving_unsupported_numbers(store):
    role = {"id": "role:123", "title": "Backend Engineer", "company": "Acme"}
    base = LATEX.replace("API integrations", "software integrations")
    class Model:
        calls = 0
        def invoke(self, messages):
            self.calls += 1
            draft = LATEX.replace("Java services", "Java backend services")
            if self.calls == 1:
                draft = draft.replace("\\end{document}", "Claimed 999 users.\\end{document}")
            return type("Reply", (), {"content": draft})()
    model = Model()
    result = create_for_role({}, store, role, reference(base), model=model,
                             compiler=lambda source: b"%PDF-1.4\nexample",
                             description=DESCRIPTION, requirements=REQUIREMENTS,
                             evidence_text="Built API integrations for production teams.",
                             pdf_text=lambda _: reference(LATEX)["text"])
    assert model.calls == 2
    assert "999" not in result["latex"]










def test_applied_requires_resume_version(store):
    store.put("role", "r1", {"company": "Acme", "title": "Engineer"})
    response = call(store, "POST", "/api/applied", json.dumps({"id": "r1"}), cookie=signed_in())
    assert response["statusCode"] == 409
    assert store.get("applied", "r1") is None




def test_compile_client_calls_worker_tool_and_checks_pdf():
    pdf = b"%PDF-1.4\nexample"
    class Result:
        returncode = 0
        stdout = "\n".join(json.dumps(reply) for reply in [
            {"jsonrpc": "2.0", "id": 1, "result": {"serverInfo": {"name": "overleaf-worker"}}},
            {"jsonrpc": "2.0", "id": 2, "result": {"content": [
                {"type": "text", "text": base64.b64encode(pdf).decode()}]}},
        ])
    def runner(command, **kwargs):
        assert command[:3] == ["docker", "run", "--rm"]
        assert '"name": "compile_latex"' in kwargs["input"]
        return Result()
    assert compile_with_mcp(LATEX, runner=runner) == pdf


