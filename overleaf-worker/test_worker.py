"""Offline checks for MCP shape and edit guards."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import worker


class WorkerTests(unittest.TestCase):
    def test_mcp_tools_are_discoverable(self):
        reply = worker.dispatch({"method": "tools/list"})
        names = {tool["name"] for tool in reply["tools"]}
        self.assertEqual(names, {"list_projects", "list_files", "sync_project",
                                 "read_file", "edit_file", "rewrite_file", "compile_latex"})

    def test_initialize_negotiates_handshake_version(self):
        reply = worker.dispatch({"method": "initialize", "params": {
            "protocolVersion": "2025-06-18"}})
        self.assertEqual(reply["protocolVersion"], "2025-06-18")

    def test_paths_cannot_escape_or_access_git(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("../private", ".git/config", "/etc/passwd", "x\\y"):
                with self.assertRaises(ValueError):
                    worker.safe_file(root, name)

    def test_edit_requires_exactly_one_occurrence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "main.tex").write_text("Old Old")
            with patch.object(worker, "checkout", return_value=(root, "token")):
                reply = worker.dispatch({"method": "tools/call", "params": {
                    "name": "edit_file", "arguments": {"project": "cv", "path": "main.tex",
                    "old_text": "Old", "new_text": "New"}}})
            self.assertTrue(reply["isError"])
            self.assertEqual((root / "main.tex").read_text(), "Old Old")

    def test_rewrite_rejects_stale_content(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "main.tex").write_text("Current")
            with patch.object(worker, "checkout", return_value=(root, "token")):
                reply = worker.dispatch({"method": "tools/call", "params": {
                    "name": "rewrite_file", "arguments": {"project": "cv", "path": "main.tex",
                    "expected_content": "Old", "content": "New"}}})
            self.assertTrue(reply["isError"])
            self.assertEqual((root / "main.tex").read_text(), "Current")

    def test_project_tokens_come_from_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "projects.json"
            config.write_text(json.dumps({"projects": {"cv": {
                "project_id": "abc123", "token_env": "CV_TOKEN"}}}))
            with patch.object(worker, "CONFIG", config), patch.dict(worker.os.environ, {"CV_TOKEN": "secret"}):
                self.assertEqual(worker.project("cv")[1], "secret")

    def test_edit_commits_and_pushes_to_a_local_remote(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            remote, root = base / "remote.git", base / "checkout"
            subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
            subprocess.run(["git", "clone", str(remote), str(root)], check=True, capture_output=True)
            (root / "main.tex").write_text("Original resume")
            for args in (["add", "main.tex"],
                         ["-c", "user.name=Test", "-c", "user.email=test@localhost",
                          "commit", "-m", "Initial"], ["push", "-u", "origin", "HEAD"]):
                subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
            with patch.object(worker, "checkout", return_value=(root, "token")):
                reply = worker.call("edit_file", {"project": "cv", "path": "main.tex",
                                                  "old_text": "Original", "new_text": "Updated"})
            self.assertIn("pushed", reply)
            pushed = subprocess.run(["git", "--git-dir", str(remote), "show", "HEAD:main.tex"],
                                    text=True, capture_output=True, check=True)
            self.assertEqual(pushed.stdout, "Updated resume")


if __name__ == "__main__":
    unittest.main()
