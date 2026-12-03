"""Fixtures shared between test files."""

import pytest

from tests.test_dashboard import store as dashboard_store  # noqa: F401 - a pytest fixture


@pytest.fixture(autouse=True)
def isolated_resume_diagnostics(monkeypatch, tmp_path):
    from agent import resume_diagnostics

    monkeypatch.setattr(resume_diagnostics, "LOG_PATH", tmp_path / "resume-tailoring.jsonl")
