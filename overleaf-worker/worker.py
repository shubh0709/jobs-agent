"""Small stdio MCP server for separate, multi-project Overleaf Git access."""

import base64
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

CONFIG = Path(os.environ.get("OVERLEAF_CONFIG_FILE", "/config/projects.json"))
CACHE = Path(os.environ.get("OVERLEAF_CACHE_DIR", "/cache"))
ASKPASS = Path(__file__).with_name("askpass.sh")


def projects():
    data = json.loads(CONFIG.read_text())
    result = data.get("projects")
    if not isinstance(result, dict):
        raise TypeError("Configuration needs a projects object")
    return result


def project(alias):
    entry = projects().get(alias)
    if not isinstance(entry, dict):
        raise TypeError(f"Unknown project: {alias}")
    project_id = entry.get("project_id", "")
    token_env = entry.get("token_env", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", project_id):
        raise ValueError("Invalid Overleaf project ID")
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*", token_env):
        raise ValueError("Invalid token environment variable name")
    token = os.environ.get(token_env, "")
    if not token:
        raise ValueError(f"Missing token environment variable: {token_env}")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", alias):
        raise ValueError("Project alias may only contain letters, digits, _ and -")
    return entry, token


def git(args, directory=None, token=None):
    env = os.environ.copy()
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1"})
    if token:
        env.update({"GIT_ASKPASS": str(ASKPASS), "OVERLEAF_GIT_TOKEN": token})
    command = ["git", "-c", "credential.helper=", *args]
    result = subprocess.run(command, cwd=directory, env=env, text=True,
                            capture_output=True, timeout=90, check=False)
    if result.returncode:
        # Git errors can include authenticated URLs from a misconfigured remote.
        raise RuntimeError(f"Git operation failed ({args[0]}). Check project access and network.")
    return result.stdout.strip()


def checkout(alias, *, refresh=True):
    entry, token = project(alias)
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / alias
    if not (path / ".git").exists():
        if path.exists():
            raise ValueError("Cache path exists but is not a Git checkout")
        git(["clone", f"https://git.overleaf.com/{entry['project_id']}", str(path)], token=token)
    if refresh:
        if git(["status", "--porcelain"], path):
            raise ValueError("Local checkout has changes; resolve them before syncing")
        git(["pull", "--ff-only"], path, token)
    return path, token


def safe_file(root, name):
    if not isinstance(name, str) or not name or "\\" in name:
        raise ValueError("A relative file path is required")
    target = (root / name).resolve()
    if not target.is_relative_to(root.resolve()) or ".git" in Path(name).parts:
        raise ValueError("File path must stay inside the project")
    return target


def save(alias, filename, content, expected=None):
    root, token = checkout(alias)
    target = safe_file(root, filename)
    if not target.is_file() or target.is_symlink():
        raise ValueError("File does not exist or is a symlink")
    original = target.read_text(encoding="utf-8")
    if expected is not None and original != expected:
        raise ValueError("File changed since it was read; sync and review before editing")
    if original == content:
        return "No change"
    if git(["rev-list", "@{upstream}..HEAD"], root):
        raise ValueError("Local commits are waiting to be pushed; resolve them before editing")
    target.write_text(content, encoding="utf-8")
    git(["add", "--", filename], root)
    git(["-c", "user.name=Overleaf Worker", "-c", "user.email=worker@localhost",
         "commit", "-m", f"Update {filename}"], root)
    # A failed push leaves the commit in the cache for manual inspection.
    git(["push"], root, token)
    return f"Updated {filename} in {alias} and pushed to Overleaf"


def call(name, args):
    alias = args.get("project", "")
    if name == "compile_latex":
        source = args.get("source", "")
        if not isinstance(source, str) or not source or len(source.encode()) > 200_000:
            raise ValueError("LaTeX source must be between 1 and 200,000 bytes")
        if "\\begin{document}" not in source or "\\end{document}" not in source:
            raise ValueError("A complete LaTeX document is required")
        with tempfile.TemporaryDirectory(prefix="overleaf-compile-") as directory:
            root = Path(directory)
            (root / "resume.tex").write_text(source, encoding="utf-8")
            result = subprocess.run(["latexmk", "-pdf", "-interaction=nonstopmode",
                                     "-halt-on-error", "-no-shell-escape", "resume.tex"],
                                    cwd=root, capture_output=True, timeout=60, check=False)
            pdf = root / "resume.pdf"
            if result.returncode or not pdf.exists():
                raise ValueError("LaTeX compilation failed; check packages and document syntax")
            data = pdf.read_bytes()
            if len(data) > 5_000_000:
                raise ValueError("Compiled PDF exceeds the 5 MB limit")
            return base64.b64encode(data).decode("ascii")
    if name == "list_projects":
        return [{"alias": key, "name": value.get("name", key)}
                for key, value in projects().items()]
    if name == "list_files":
        root, _ = checkout(alias)
        return [p.relative_to(root).as_posix() for p in sorted(root.rglob("*"))
                if p.is_file() and ".git" not in p.relative_to(root).parts]
    if name == "sync_project":
        checkout(alias)
        return f"Synced {alias}"
    if name == "read_file":
        root, _ = checkout(alias)
        target = safe_file(root, args.get("path"))
        if not target.is_file() or target.is_symlink():
            raise ValueError("File does not exist or is a symlink")
        return target.read_text(encoding="utf-8")
    if name == "edit_file":
        old = args.get("old_text", "")
        new = args.get("new_text", "")
        if not old or not isinstance(new, str):
            raise ValueError("old_text and new_text are required")
        root, _ = checkout(alias)
        target = safe_file(root, args.get("path"))
        if not target.is_file() or target.is_symlink():
            raise ValueError("File does not exist or is a symlink")
        current = target.read_text(encoding="utf-8")
        if current.count(old) != 1:
            raise ValueError("old_text must match exactly once")
        return save(alias, args["path"], current.replace(old, new, 1), current)
    if name == "rewrite_file":
        content = args.get("content")
        expected = args.get("expected_content")
        if not isinstance(content, str) or not isinstance(expected, str):
            raise ValueError("content and expected_content are required")
        return save(alias, args.get("path"), content, expected)
    raise ValueError(f"Unknown tool: {name}")


TOOLS = [
    ("list_projects", "List configured Overleaf projects", {}),
    ("list_files", "List files in a project", {"project": "string"}),
    ("sync_project", "Pull latest project changes", {"project": "string"}),
    ("read_file", "Read a project file", {"project": "string", "path": "string"}),
    ("edit_file", "Replace one exact occurrence and push", {"project": "string", "path": "string", "old_text": "string", "new_text": "string"}),
    ("rewrite_file", "Replace a file only if expected_content matches, then push", {"project": "string", "path": "string", "expected_content": "string", "content": "string"}),
    ("compile_latex", "Compile one LaTeX document and return base64 PDF", {"source": "string"}),
]
HANDSHAKE_VERSIONS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}


def dispatch(message):
    method = message.get("method")
    if method == "initialize":
        requested = message.get("params", {}).get("protocolVersion")
        version = requested if requested in HANDSHAKE_VERSIONS else "2025-11-25"
        return {"protocolVersion": version, "capabilities": {"tools": {}},
                "serverInfo": {"name": "overleaf-worker", "version": "0.1.0"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [{"name": name, "description": description,
                "inputSchema": {"type": "object", "properties": {
                    key: {"type": kind} for key, kind in fields.items()},
                    "required": list(fields), "additionalProperties": False}}
                for name, description, fields in TOOLS]}
    if method == "tools/call":
        params = message.get("params", {})
        try:
            value = call(params.get("name"), params.get("arguments") or {})
            return {"content": [{"type": "text", "text": json.dumps(value) if isinstance(value, list) else value}]}
        except (TypeError, ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            return {"content": [{"type": "text", "text": str(error)}], "isError": True}
    raise ValueError("Unsupported MCP method")


def main():
    for line in sys.stdin:
        message = None
        try:
            message = json.loads(line)
            if "id" not in message:
                continue
            response = {"jsonrpc": "2.0", "id": message["id"], "result": dispatch(message)}
        except Exception as error:  # noqa: BLE001 - JSON-RPC must return an error per request
            response = {"jsonrpc": "2.0", "id": message.get("id") if isinstance(message, dict) else None,
                        "error": {"code": -32603, "message": str(error)}}
        print(json.dumps(response), flush=True)


if __name__ == "__main__":
    main()
