from io import BytesIO

from pypdf import PdfReader

from agent.resume_tailoring import _plain_pdf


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
