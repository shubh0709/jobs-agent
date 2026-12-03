from io import BytesIO

from pypdf import PdfReader

from agent.resume_tailoring import _plain_pdf, _tailor_plain_pdf
from agent.resume_requirements import supporting_excerpt


def test_plain_resume_pdf_is_searchable():
    pdf = _plain_pdf(
        "EXPERIENCE\nBuilt reliable services in Python.\n\nSKILLS\nPython, SQL",
        "Software Engineer",
        "Acme",
    )

    assert pdf.startswith(b"%PDF-")
    extracted = " ".join(page.extract_text() or "" for page in PdfReader(BytesIO(pdf)).pages)
    assert "Software Engineer" in extracted
    assert "Built reliable services in Python." in extracted
    assert "Python, SQL" in extracted


def test_tailoring_refines_until_supported_coverage_plateaus(monkeypatch):
    class Model:
        def __init__(self):
            self.responses = [
                "EXPERIENCE\n" + "Built Python services. " * 20,
                "EXPERIENCE\n" + "Built Python services with PostgreSQL. " * 15,
            ]

        def invoke_text(self, _messages):
            return self.responses.pop(0)

    monkeypatch.setattr("agent.resume_tailoring.record", lambda *_args, **_kwargs: None)
    result = _tailor_plain_pdf(
        "A complete job description.",
        "Built Python services. " * 20,
        "Used PostgreSQL for production data storage.",
        {"id": "r1", "title": "Engineer", "company": "Example"},
        Model(),
        requirements=["Python", "PostgreSQL", "Kubernetes"],
    )

    assert result["score"] == 67
    assert result["baseline"] == 33
    assert result["achievable"] == 67
    assert result["revisions"] == 1
    assert result["stop_reason"] == "remaining JD requirements have no source evidence"
    assert result["missing"] == ["Kubernetes"]


def test_future_aspiration_is_not_work_experience_evidence():
    answer = "I have a personal dream of building a school inspired by mentorship."
    assert supporting_excerpt(answer, "mentorship skills") == ""
