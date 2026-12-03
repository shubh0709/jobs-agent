"""The application uses ChatGPT-signed-in Codex without an API key."""

import json
import subprocess
from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage, SystemMessage

from agent.codex_cli import CodexModel
from agent.resume_requirements import JobRequirements


def test_structured_codex_uses_chatgpt_login_and_ephemeral_read_only_run(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-leak")
    monkeypatch.setenv("OTHER_API_KEY", "must-not-leak")
    calls = []

    def runner(command, **kwargs):
        calls.append((command, kwargs))
        assert "OPENAI_API_KEY" not in kwargs["env"]
        assert "OTHER_API_KEY" not in kwargs["env"]
        if command[1:3] == ["login", "status"]:
            return subprocess.CompletedProcess(command, 0, "", "Logged in using ChatGPT\n")
        assert command[1:5] == ["exec", "--ephemeral", "--ignore-user-config", "--sandbox"]
        assert command[5] == "read-only"
        assert Path(command[command.index("-C") + 1]).is_dir()
        schema = json.loads(Path(command[command.index("--output-schema") + 1]).read_text())
        assert schema["additionalProperties"] is False
        assert "Do not read files" in kwargs["input"]
        return subprocess.CompletedProcess(command, 0, json.dumps({"items": [
            {"quote": "Python and REST APIs", "alternatives": ["Python"]}]}), "")

    result = CodexModel(runner=runner, executable="/usr/local/bin/codex").with_structured_output(
        JobRequirements).invoke([SystemMessage(content="Extract requirements"),
                                 HumanMessage(content="Python and REST APIs")])
    assert result.items[0].alternatives == ["Python"]
    assert len(calls) == 2


def test_codex_rejects_api_key_login_before_sending_resume():
    calls = []

    def runner(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, "Logged in using an API key\n", "")

    with pytest.raises(RuntimeError, match="signed in with ChatGPT"):
        CodexModel(runner=runner, executable="codex").invoke_text(
            [HumanMessage(content="private")]
        )
    assert len(calls) == 1








