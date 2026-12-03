"""Run the company-feed workflow and dashboard on localhost, without AWS or Google.

.venv/bin/python scripts/local.py refresh
.venv/bin/python scripts/local.py serve --port 8765
"""

import argparse
import base64
import errno
import hashlib
import io
import json
import secrets
import socket
import sys
import threading
import time
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.auth import DOCUMENT_SCOPES
from agent.runtime import run_local_roles, suggest_tweaks
from agent.settings import load_settings
from agent.store import open_store
from dashboard_function import handler, make_session


class LiveRun:
    """Observable run events; only actions and results, never model reasoning or secrets."""

    def __init__(self) -> None:
        self.condition = threading.Condition()
        self.status = "idle"
        self.events = []
        self.sequence = 0
        self.summary = None
        self.error = ""
        self.items = []
        self.activity = []
        self.database_changes = []

    def emit(self, stage: str, message: str) -> None:
        with self.condition:
            self.sequence += 1
            self.events.append(
                {
                    "seq": self.sequence,
                    "at": datetime.now(UTC).isoformat(),
                    "stage": stage,
                    "message": message,
                }
            )
            self.events = self.events[-500:]
            self.condition.notify_all()

    def snapshot(self) -> dict:
        with self.condition:
            return {
                "status": self.status,
                "events": list(self.events),
                "seq": self.sequence,
                "summary": self.summary,
                "error": self.error,
                "items": [dict(item) for item in self.items],
                "activity": list(self.activity),
                "database_changes": list(self.database_changes),
            }

    def record_database_change(self, operation: str, kind: str, record_id: str) -> None:
        with self.condition:
            self.database_changes.append({"at": datetime.now(UTC).isoformat(),
                                          "operation": operation, "kind": kind,
                                          "id": record_id})
            self.database_changes = self.database_changes[-100:]
            self.condition.notify_all()

    def emit_activity(self, role_id: str, message: str) -> None:
        with self.condition:
            self.activity.append({"id": role_id, "at": datetime.now(UTC).isoformat(),
                                  "message": message[:300]})
            self.activity = self.activity[-300:]
            self.condition.notify_all()

    def update_item(self, role_id: str, status: str, detail: str = "") -> None:
        with self.condition:
            for item in self.items:
                if item["id"] == role_id:
                    item.update(status=status, detail=detail)
                    break
            self.condition.notify_all()

    def add_item(self, item: dict) -> None:
        with self.condition:
            if not any(existing["id"] == item["id"] for existing in self.items):
                self.items.append(dict(item))
            self.condition.notify_all()

    def events_after(self, after: int) -> list[dict]:
        with self.condition:
            if not any(event["seq"] > after for event in self.events):
                self.condition.wait(timeout=15)
            return [event for event in self.events if event["seq"] > after]

    def start(self, work, *, label="career-site refresh", items=None) -> bool:
        with self.condition:
            if self.status == "running":
                return False
            self.status = "running"
            self.events = []
            self.summary = None
            self.error = ""
            self.items = [dict(item, status="queued", detail="Waiting to start") for item in (items or [])]
        self.emit("start", f"Started {label}")

        def run():
            try:
                summary = work(self.emit)
            except Exception as error:  # noqa: BLE001 - keep the server running
                with self.condition:
                    self.status = "error"
                    self.error = str(error)
                    for item in self.items:
                        if item["status"] in ("queued", "working"):
                            item.update(status="stopped", detail=str(error)[:300])
                self.emit("error", f"{label} failed: {type(error).__name__}: {error}")
            else:
                with self.condition:
                    self.status = "done"
                    self.summary = summary
                if "applications" in summary:
                    submitted = sum(a["status"] == "submitted" for a in summary["applications"])
                    message = f"Finished: {submitted} confirmed submissions, {summary['review_tabs']} tabs need review"
                    if summary.get("queued"):
                        message += f"; {summary['queued']} jobs remain queued"
                else:
                    message = (f"Finished: {summary['open_roles']} open roles, "
                               f"{summary['actions']} actions, {len(summary['feed_errors'])} feed errors")
                self.emit("done", message)

        threading.Thread(target=run, daemon=True, name="career-sites-refresh").start()
        return True



class ObservedStore:
    """Transparent store proxy that records writes for the local playground view."""

    def __init__(self, store, live_run: LiveRun):
        self._store, self._live_run = store, live_run

    def __getattr__(self, name):
        return getattr(self._store, name)

    def put(self, kind, record_id, data):
        result = self._store.put(kind, record_id, data)
        self._live_run.record_database_change("put", kind, record_id)
        return result

    def add_if_new(self, kind, record_id, data):
        result = self._store.add_if_new(kind, record_id, data)
        if result:
            self._live_run.record_database_change("add", kind, record_id)
        return result

    def delete(self, kind, record_id):
        result = self._store.delete(kind, record_id)
        self._live_run.record_database_change("delete", kind, record_id)
        return result


QUEUE_KIND = "application_queue_item"


def iso_datetime(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, UTC).isoformat() if value else ""
    return value or ""


def queue_records(store):
    return sorted(store.list(QUEUE_KIND), key=lambda item: item.get("enqueued_at", ""))


def sync_application_run(run: LiveRun, store) -> None:
    records = queue_records(store)
    with run.condition:
        run.items = [{"id": item["id"], "company": item.get("company", "Unknown company"),
                      "title": item.get("title", "Untitled role"),
                      "status": item.get("status", "queued"),
                      "detail": item.get("detail", "Waiting to start")}
                     for item in records]
        run.activity = sorted(
            [{"id": item["id"], "at": event["at"], "message": event["message"]}
             for item in records for event in item.get("activity", [])],
            key=lambda event: event["at"],
        )[-300:]
        run.condition.notify_all()


def archive_application_results(store, results) -> None:
    """Keep a persistent SQLite history row for each completed queue attempt."""
    for result in results:
        role_id = result.get("id", "")
        if not role_id:
            continue
        queued = store.get(QUEUE_KIND, role_id) or {}
        attempt = store.get("application_attempt", role_id) or {}
        role = store.get("role", role_id) or {}
        version_id = attempt.get("resume_version_id") or queued.get("resume_version_id", "")
        version = (store.get("resume_version", version_id) if version_id else {}) or {}
        applied = store.get("applied", role_id) or {}
        completed_at = queued.get("completed_at") or attempt.get("completed_at") or datetime.now(UTC).isoformat()
        started_at = queued.get("started_at") or attempt.get("started_at") or completed_at
        history_id = f"{role_id}:{hashlib.sha256(started_at.encode()).hexdigest()[:16]}"
        record = {
            "role_id": role_id,
            "company": attempt.get("company") or queued.get("company") or role.get("company", ""),
            "title": attempt.get("title") or queued.get("title") or role.get("title", ""),
            "url": attempt.get("url") or role.get("url", ""),
            "application_status": result.get("status") or attempt.get("status", "completed"),
            "queue_status": "done",
            "enqueued_at": queued.get("enqueued_at", ""),
            "role_posted_at": role.get("posted", ""),
            "role_first_seen_at": role.get("first_seen_at", ""),
            "started_at": started_at,
            "attempt_recorded_at": iso_datetime(attempt.get("at")),
            "completed_at": completed_at,
            "submitted_at": iso_datetime(applied.get("at") or attempt.get("submitted_at")),
            "applied_at": iso_datetime(applied.get("at") or attempt.get("submitted_at")),
            "submit_clicked_at": iso_datetime(attempt.get("submit_clicked_at")),
            "browser_mode": attempt.get("browser_mode") or queued.get("browser_mode", ""),
            "resume_version_id": version_id,
            "resume_filename": version.get("filename", Path(attempt.get("resume_path", "")).name),
            "resume_sha256": version.get("pdf_sha256", ""),
            "resume_path": attempt.get("resume_path", ""),
            "resume_match_percent": attempt.get("match_percent", version.get("match_percent")),
            "resume_uploaded": attempt.get("resume_uploaded", False),
            "filled_fields": attempt.get("filled_fields", []),
            "pending": attempt.get("pending", result.get("pending", [])),
            "error": attempt.get("error") or result.get("error", ""),
            "requirements": attempt.get("requirements", []),
            "missing_requirements": attempt.get("missing_requirements", []),
            "recorded_at": datetime.now(UTC).isoformat(),
        }
        store.put("application_history", history_id, record)
        queue_fields = {key: value for key, value in queued.items() if key not in ("kind", "id")}
        queue_fields.update(status="done", completed_at=completed_at, history_id=history_id)
        store.put(QUEUE_KIND, role_id, queue_fields)


def backfill_application_history(store) -> None:
    """Create reference rows for earlier completed attempts where enough data remains."""
    existing = {item.get("role_id") for item in store.list("application_history")}
    active_queue = {item["id"] for item in queue_records(store)
                    if item.get("status") in ("queued", "working")}
    in_progress = {"opening job", "reading description", "tailoring resume", "resume saved",
                   "submitting", "reading job description", "resume attached"}
    for attempt in store.list("application_attempt"):
        role_id = attempt.get("id", "")
        if (not role_id or role_id in existing or role_id in active_queue
                or attempt.get("status") in in_progress):
            continue
        role = store.get("role", role_id) or {}
        version_id = attempt.get("resume_version_id", "")
        version = (store.get("resume_version", version_id) if version_id else {}) or {}
        applied = store.get("applied", role_id) or {}
        old_at = iso_datetime(attempt.get("at", 0))
        completed_at = attempt.get("completed_at") or old_at or datetime.now(UTC).isoformat()
        started_at = attempt.get("started_at") or completed_at
        attempt_hash = hashlib.sha256(f"legacy:{role_id}:{completed_at}".encode()).hexdigest()[:16]
        record = {
            "role_id": role_id,
            "company": attempt.get("company") or role.get("company", ""),
            "title": attempt.get("title") or role.get("title", ""),
            "url": attempt.get("url") or role.get("url", ""),
            "application_status": attempt.get("status", "completed"),
            "queue_status": "done", "enqueued_at": "",
            "role_posted_at": role.get("posted", ""),
            "role_first_seen_at": role.get("first_seen_at", ""),
            "started_at": started_at, "attempt_recorded_at": iso_datetime(attempt.get("at")),
            "completed_at": completed_at,
            "submitted_at": iso_datetime(applied.get("at") or attempt.get("submitted_at")),
            "applied_at": iso_datetime(applied.get("at") or attempt.get("submitted_at")),
            "submit_clicked_at": iso_datetime(attempt.get("submit_clicked_at")),
            "browser_mode": attempt.get("browser_mode", ""),
            "resume_version_id": version_id,
            "resume_filename": version.get("filename", Path(attempt.get("resume_path", "")).name),
            "resume_sha256": version.get("pdf_sha256", ""),
            "resume_path": attempt.get("resume_path", ""),
            "resume_match_percent": attempt.get("match_percent", version.get("match_percent")),
            "resume_uploaded": attempt.get("resume_uploaded", False),
            "filled_fields": attempt.get("filled_fields", []),
            "pending": attempt.get("pending", []), "error": attempt.get("error", ""),
            "requirements": attempt.get("requirements", []),
            "missing_requirements": attempt.get("missing_requirements", []),
            "recorded_at": datetime.now(UTC).isoformat(),
            "legacy_backfill": True,
        }
        history_id = f"legacy:{role_id}:{attempt_hash}"
        store.put("application_history", history_id, record)
        existing.add(role_id)
    for queued in queue_records(store):
        if queued.get("status") in ("done", "completed") and not queued.get("history_id"):
            attempt = store.get("application_attempt", queued["id"]) or {}
            archive_application_results(store, [{"id": queued["id"],
                                                "status": attempt.get("status") or queued.get("detail", "completed")}])


def start_application_queue(env, store, apply_run: LiveRun) -> bool:
    pending = [item for item in queue_records(store) if item.get("status") == "queued"]
    if not pending:
        return False
    run_items = [{"id": item["id"], "company": item.get("company", "Unknown company"),
                  "title": item.get("title", "Untitled role")} for item in pending]

    def work(emit):
        applications = []
        while True:
            queued = [item for item in queue_records(store) if item.get("status") == "queued"]
            if not queued:
                break
            settings = store.get("application_settings", "current") or {}
            concurrency = max(1, min(10, int(settings.get("max_concurrent_jobs", 3))))
            first = queued[0]
            signature = tuple(first.get(key) for key in ("browser_mode", "auto_submit", "regenerate_resumes"))
            batch = []
            for item in queued:
                item_signature = tuple(item.get(key) for key in ("browser_mode", "auto_submit", "regenerate_resumes"))
                if item_signature != signature or len(batch) >= concurrency:
                    break
                batch.append(item)
            role_ids = [item["id"] for item in batch]
            for item in batch:
                role_id = item["id"]
                fields = {key: value for key, value in item.items() if key not in ("kind", "id")}
                fields.update(status="working", detail="Waiting for an application worker",
                              started_at=datetime.now(UTC).isoformat(),
                              attempt_count=int(fields.get("attempt_count", 0)) + 1)
                store.put(QUEUE_KIND, role_id, fields)
                apply_run.add_item({"id": role_id, "company": item.get("company", "Unknown company"),
                                    "title": item.get("title", "Untitled role"),
                                    "status": "working", "detail": fields["detail"]})

            def update(item_id, status, detail=""):
                saved = store.get(QUEUE_KIND, item_id)
                if saved:
                    fields = {key: value for key, value in saved.items() if key not in ("kind", "id")}
                    fields.update(status="done" if status == "completed" else status, detail=detail)
                    if status == "completed":
                        fields.setdefault("completed_at", datetime.now(UTC).isoformat())
                    store.put(QUEUE_KIND, item_id, fields)
                apply_run.update_item(item_id, status, detail)
                if status == "completed":
                    archive_application_results(store, [{"id": item_id, "status": detail}])

            def activity(item_id, message):
                saved = store.get(QUEUE_KIND, item_id) or {}
                fields = {key: value for key, value in saved.items() if key not in ("kind", "id")}
                history = list(fields.get("activity", []))
                history.append({"at": datetime.now(UTC).isoformat(), "message": message[:300]})
                fields["activity"] = history[-100:]
                store.put(QUEUE_KIND, item_id, fields)
                apply_run.emit_activity(item_id, message)

            emit("apply", f"Processing the next {len(batch)} queued job(s), in queue order")
            try:
                from agent.apply_browser import prepare_selected
                result = prepare_selected(
                    env, store, role_ids, emit,
                    auto_submit=first.get("auto_submit", False),
                    regenerate_resumes=first.get("regenerate_resumes", False),
                    browser_mode=first.get("browser_mode", "isolated"),
                    update=update, activity=activity,
                    max_concurrency=concurrency,
                )
            except Exception as error:  # keep this and later jobs available for a retry
                for role_id in role_ids:
                    saved = store.get(QUEUE_KIND, role_id) or {}
                    if saved.get("status") == "working":
                        update(role_id, "queued", f"Paused: {str(error)[:250]}")
                emit("apply", f"Queue paused: {type(error).__name__}: {error}")
                break
            applications.extend(result.get("applications", []))
            archive_application_results(store, result.get("applications", []))
        remaining = sum(item.get("status") == "queued" for item in queue_records(store))
        review_tabs = sum(app.get("status") in (
            "opened", "review", "needs answers", "needs review", "submit clicked", "submit uncertain"
        ) for app in applications)
        return {"applications": applications, "review_tabs": review_tabs,
                "queued": remaining}

    return apply_run.start(work, label="Persistent Chrome application queue", items=run_items)


class LocalTasks:
    def __init__(self, env, store, live_run: LiveRun) -> None:
        self.env, self.store, self.live_run = env, store, live_run

    def invoke(self, *, FunctionName, InvocationType, Payload):
        task = json.loads(Payload)
        if InvocationType == "Event":
            self.live_run.start(lambda emit: run_local_roles(self.env, progress=emit,
                                                             store=self.store))
            return {"StatusCode": 202}
        if task.get("task") in (None, "roles"):
            result = run_local_roles(self.env, progress=self.live_run.emit, store=self.store)
        elif task["task"] == "tailor":
            result = suggest_tweaks(
                self.env,
                task.get("id", ""),
                task.get("description", ""),
                store=self.store,
                progress=self.live_run.emit,
            )
        elif task["task"] == "draft":
            result = {
                "ok": False,
                "error": "Gmail drafts are unavailable in local mode.",
            }
        else:
            raise ValueError("Unknown task")
        return {"Payload": io.BytesIO(json.dumps(result).encode())}


def make_handler(env, store, tasks, live_run: LiveRun, apply_run: LiveRun | None = None):
    apply_run = apply_run or LiveRun()
    submission_lock = threading.Lock()
    google_state = {"status": "ready", "error": ""}
    class LocalHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            self._handle()

        def do_POST(self):
            self._handle()

        def _handle(self):
            url = urlsplit(self.path)
            origin = self.headers.get("Origin", "")
            if not self.headers.get("Host", "").startswith("127.0.0.1:"):
                self._json_error(403, "Use the local dashboard address.")
                return
            if self.command == "POST" and origin and origin != f"http://{self.headers.get('Host', '')}":
                self._json_error(403, "Requests must come from this dashboard.")
                return
            if self.command == "GET" and url.path == "/api/local-progress":
                self._json(live_run.snapshot())
                return
            if self.command == "GET" and url.path == "/api/application-progress":
                self._json(apply_run.snapshot())
                return
            if self.command == "GET" and url.path == "/api/application-activity":
                from agent.apply_browser import RESUME_DIR
                snapshot = apply_run.snapshot()
                persisted_queue = queue_records(store)
                snapshot["items"] = [{"id": item["id"], "company": item.get("company", "Unknown company"),
                                      "title": item.get("title", "Untitled role"),
                                      "status": item.get("status", "queued"),
                                      "detail": item.get("detail", "Waiting in persistent queue")}
                                     for item in persisted_queue]
                snapshot["activity"] = sorted(
                    [{"id": item["id"], **event}
                     for item in persisted_queue for event in item.get("activity", [])],
                    key=lambda event: event["at"],
                )[-300:]
                attempts = []
                for record in store.list("application_attempt"):
                    role_id = record["id"]
                    role = store.get("role", role_id) or {}
                    attempts.append({"id": role_id, "company": record.get("company") or role.get("company", ""),
                                     "title": record.get("title") or role.get("title", ""),
                                     "status": record.get("status", ""), "error": record.get("error", ""),
                                     "missing_requirements": record.get("missing_requirements", []),
                                     "baseline_percent": record.get("baseline_percent"),
                                     "achievable_percent": record.get("achievable_percent"),
                                     "unsupported_requirements": record.get("unsupported_requirements", []),
                                     "supported_missing": record.get("supported_missing", []),
                                     "unresolved_supported": record.get("unresolved_supported", []),
                                     "pdf_lost_requirements": record.get("pdf_lost_requirements", []),
                                     "requirements": record.get("requirements", []),
                                     "pending": record.get("pending", []), "url": record.get("url", ""),
                                     "resume_version_id": record.get("resume_version_id", ""),
                                     "resume_path": record.get("resume_path", ""),
                                     "match_percent": record.get("match_percent"),
                                     "at": record.get("at", 0), "applied": bool(store.get("applied", role_id))})
                attempts.sort(key=lambda item: item["at"], reverse=True)
                history = sorted(store.list("application_history"),
                                 key=lambda item: item.get("completed_at", ""), reverse=True)
                files = [{"name": path.name, "path": str(path), "bytes": path.stat().st_size}
                         for path in sorted(RESUME_DIR.glob("*.pdf"), key=lambda p: p.stat().st_mtime, reverse=True)] if RESUME_DIR.exists() else []
                backend = "PostgreSQL" if getattr(store, "postgres", False) else "SQLite"
                database_path = "Configured PostgreSQL database" if getattr(store, "postgres", False) else str(Path(store.location).resolve())
                self._json({"run": snapshot, "attempts": attempts[:50],
                            "history": history[:100], "history_total": len(history), "files": files,
                            "resume_folder": str(RESUME_DIR.resolve()), "database": backend,
                            "database_path": database_path})
                return
            if self.command == "GET" and url.path == "/api/application-history":
                history = sorted(store.list("application_history"),
                                 key=lambda item: item.get("completed_at", ""), reverse=True)
                content = json.dumps(history, ensure_ascii=False, indent=2).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="application-history.json"')
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)
                return
            if self.command == "GET" and url.path == "/api/playground":
                queue = apply_run.snapshot()
                refresh = live_run.snapshot()
                active = sum(item.get("status") == "working" for item in queue["items"])
                waiting = sum(item.get("status") == "queued" for item in queue["items"])
                backend = "PostgreSQL" if getattr(store, "postgres", False) else "SQLite"
                db_path = ("Configured PostgreSQL database" if getattr(store, "postgres", False)
                           else str(Path(store.location).resolve()))
                chrome_status, chrome_detail = "stopped", "No Chrome debugging session detected"
                try:
                    from agent.apply_browser import CHROME, _debug_endpoint, PERSONAL_CHROME_PROFILE
                    isolated_profile = (Path(store.location).parent / "chrome-profile"
                                        if hasattr(store, "location") else ROOT / "data/chrome-profile")
                    endpoint = _debug_endpoint(isolated_profile, allow_saved=True)
                    if endpoint:
                        with socket.create_connection(("127.0.0.1", endpoint[1]), timeout=0.3):
                            chrome_status, chrome_detail = "running", f"Isolated Chrome · CDP port {endpoint[1]}"
                    elif (personal_endpoint := _debug_endpoint(PERSONAL_CHROME_PROFILE)):
                        with socket.create_connection(("127.0.0.1", personal_endpoint[1]), timeout=0.3):
                            chrome_status, chrome_detail = "running", "Signed-in Chrome debugging endpoint available"
                    elif not CHROME.exists():
                        chrome_detail = "Google Chrome is not installed at the expected macOS path"
                except (OSError, RuntimeError):
                    pass
                services = [
                    {"name": "Local dashboard and API", "status": "running",
                     "detail": f"http://127.0.0.1:{self.server.server_port}"},
                    {"name": "Career-site refresh worker", "status": refresh["status"],
                     "detail": f"{len(refresh['items'])} queued tasks" if refresh["status"] == "running" else "Idle"},
                    {"name": "Application queue workers", "status": queue["status"],
                     "detail": f"{active} active · {waiting} waiting"},
                    {"name": "Chrome browser", "status": chrome_status, "detail": chrome_detail},
                    {"name": "Resume PDF renderer", "status": "ready",
                     "detail": "ReportLab runs inside the application worker"},
                    {"name": "Overleaf / Docker worker", "status": "stopped",
                     "detail": "Not used by the default resume tailoring path"},
                    {"name": f"{backend} database", "status": "available", "detail": db_path},
                ]
                self._json({"services": services, "queue": queue,
                            "database_changes": queue["database_changes"][-50:],
                            "database": backend, "database_path": db_path})
                return
            if self.command == "GET" and url.path == "/api/local-resume":
                from agent.apply_browser import RESUME_DIR
                name = parse_qs(url.query).get("name", [""])[0]
                if not name or Path(name).name != name or not name.endswith(".pdf"):
                    self._json_error(400, "Invalid resume filename.")
                    return
                path = RESUME_DIR / name
                if path.is_symlink() or path.resolve().parent != RESUME_DIR.resolve() or not path.is_file():
                    self._json_error(404, "Resume file not found.")
                    return
                content = path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("Content-Disposition", f'inline; filename="{name}"')
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)
                return
            if self.command == "GET" and url.path == "/api/resume-diagnostics":
                from agent.resume_diagnostics import LOG_PATH
                content = LOG_PATH.read_bytes() if LOG_PATH.is_file() else b""
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="resume-tailoring.jsonl"')
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)
                return
            if self.command == "GET" and url.path == "/api/google/status":
                self._json({"status": google_state["status"], "error": google_state["error"],
                            "has_client": (ROOT / "data/google-oauth-client.json").exists(),
                            "connected": (ROOT / "token.json").exists()})
                return
            if self.command == "GET" and url.path == "/api/chrome/personal/status":
                from agent.apply_browser import personal_chrome_ready
                self._json({"ready": personal_chrome_ready()})
                return
            if self.command == "GET" and url.path == "/api/local-events":
                self._events(url.query)
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode() if length else ""
            if self.command == "POST" and url.path == "/api/google/client":
                try:
                    encoded = json.loads(body or "{}").get("content", "")
                    raw = base64.b64decode(encoded, validate=True)
                    if len(raw) > 20000 or "installed" not in json.loads(raw):
                        raise ValueError("Upload a Google Desktop OAuth client JSON file.")
                    path = ROOT / "data/google-oauth-client.json"
                    path.write_bytes(raw)
                    path.chmod(0o600)
                    self._json({"ok": True})
                except (ValueError, TypeError, UnicodeError) as error:
                    self._json_error(400, str(error))
                return
            if self.command == "POST" and url.path == "/api/google/connect":
                client = ROOT / "data/google-oauth-client.json"
                if not client.exists():
                    self._json_error(400, "Upload a Google Desktop OAuth client JSON file first.")
                    return
                if google_state["status"] == "running":
                    self._json_error(409, "Google sign-in is already running.")
                    return
                google_state.update(status="running", error="")
                def connect():
                    try:
                        from google_auth_oauthlib.flow import InstalledAppFlow
                        flow = InstalledAppFlow.from_client_secrets_file(str(client), DOCUMENT_SCOPES)
                        credentials = flow.run_local_server(port=0, access_type="offline", prompt="consent")
                        token = ROOT / "token.json"
                        token.write_text(credentials.to_json())
                        token.chmod(0o600)
                        env["GOOGLE_TOKEN_JSON"] = credentials.to_json()
                        google_state["status"] = "connected"
                    except Exception as error:  # noqa: BLE001 - displayed to owner, server stays available
                        google_state.update(status="error", error=str(error)[:300])
                threading.Thread(target=connect, daemon=True, name="google-drive-connect").start()
                self._json({"ok": True})
                return
            if self.command == "POST" and url.path == "/api/chrome/isolated/open":
                try:
                    from agent.apply_browser import open_isolated_chrome
                    settings = store.get("application_settings", "current") or {}
                    open_isolated_chrome(store, settings.get("isolated_google_email", ""))
                    self._json({"ok": True, "message": "Isolated Chrome opened. Sign in to Google there once."})
                except (ValueError, RuntimeError, OSError) as error:
                    self._json_error(400, str(error))
                return
            if self.command == "POST" and url.path == "/api/application-queue/start":
                if apply_run.snapshot()["status"] == "running":
                    self._json_error(409, "The application queue is already processing jobs.")
                    return
                if not start_application_queue(env, store, apply_run):
                    self._json_error(400, "There are no queued jobs to process.")
                    return
                self._json({"ok": True, "message": "Queued jobs resumed in order."})
                return
            if self.command == "POST" and url.path == "/api/apply":
                try:
                    data = json.loads(body or "{}")
                    ids, links = data.get("ids", []), data.get("links", [])
                    auto_submit = data.get("auto_submit", False)
                    regenerate_resumes = data.get("regenerate_resumes", False)
                    browser_mode = data.get("browser_mode", "isolated")
                    if (not isinstance(ids, list) or not isinstance(links, list) or not ids and not links
                            or len(ids) + len(links) > 1000
                            or any(not isinstance(i, str) or len(i) > 300 for i in ids)
                            or any(not isinstance(link, str) or len(link) > 2000 for link in links)
                            or not isinstance(auto_submit, bool) or not isinstance(regenerate_resumes, bool)):
                        self._json_error(400, "Select or enter 1 to 1000 roles.")
                        return
                    if browser_mode not in ("isolated", "personal"):
                        self._json_error(400, "Choose signed-in Chrome or isolated Chrome.")
                        return
                    if browser_mode == "personal":
                        from agent.apply_browser import personal_chrome_ready
                        if not personal_chrome_ready():
                            self._json_error(400, "Enable Remote Debugging in your signed-in Chrome at chrome://inspect/#remote-debugging first.")
                            return
                    if links:
                        from agent.direct_links import add_links
                        ids = list(dict.fromkeys(ids + add_links(store, links)))
                    ids = list(dict.fromkeys(ids))
                    added, already_queued = 0, 0
                    for role_id in ids:
                        existing = store.get(QUEUE_KIND, role_id) or {}
                        if existing.get("status") in ("queued", "working"):
                            already_queued += 1
                            continue
                        role = store.get("role", role_id) or {}
                        queued = {"company": role.get("company", "Unknown company"),
                                  "title": role.get("title", "Untitled role"),
                                  "status": "queued", "detail": "Waiting in persistent queue",
                                  "enqueued_at": datetime.now(UTC).isoformat(),
                                  "browser_mode": browser_mode, "auto_submit": auto_submit,
                                  "regenerate_resumes": regenerate_resumes, "activity": []}
                        store.put(QUEUE_KIND, role_id, queued)
                        apply_run.add_item({"id": role_id, "company": queued["company"],
                                            "title": queued["title"], "status": "queued",
                                            "detail": queued["detail"]})
                        added += 1
                    started = False
                    if apply_run.snapshot()["status"] != "running":
                        started = start_application_queue(env, store, apply_run)
                    message = (f"Added {added} job(s) to the persistent queue; "
                               f"{already_queued} were already queued.")
                    if started:
                        message += " Processing starts now, up to three jobs at a time by default."
                    elif apply_run.snapshot()["status"] == "running":
                        message += " They will be picked up by the running queue."
                    self._json({"ok": True, "message": message})
                except (ValueError, TypeError) as error:
                    self._json_error(400, str(error))
                return
            if self.command == "POST" and url.path == "/api/application/submit":
                try:
                    data = json.loads(body or "{}")
                    if data.get("confirmed") is not True or not isinstance(data.get("id"), str):
                        raise ValueError("Confirm the specific role before submitting.")
                    from agent.apply_browser import submit_prepared
                    with submission_lock:
                        self._json(submit_prepared(store, data["id"]))
                except (ValueError, RuntimeError, TypeError, OSError) as error:
                    self._json_error(400, str(error))
                return
            event = {
                "requestContext": {"http": {"method": self.command}},
                "rawPath": url.path,
                "queryStringParameters": {
                    k: v[0] for k, v in parse_qs(url.query).items()
                },
                "body": body,
                "cookies": [
                    f"session={make_session(env['DASHBOARD_SECRET'], time.time())}"
                ],
            }
            try:
                reply = handler(event, None, env=env, store=store, lambda_client=tasks)
                status = reply["statusCode"]
                content_type = reply.get("headers", {}).get(
                    "content-type", "text/plain"
                )
                payload = reply.get("body", "")
                if url.path == "/" and status == 200:
                    payload = payload.replace(
                        '<button id="refresh"', '<button id="refresh" hidden'
                    )
                    payload = payload.replace(
                        "<script>\nconst TABS",
                        "<script>window.LOCAL_MODE = true;</script>\n<script>\nconst TABS",
                    )
            except Exception as error:  # noqa: BLE001 - return an HTTP error for a failed run
                status, content_type = 500, "application/json"
                payload = json.dumps({"error": str(error)})
            encoded = payload.encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def _json(self, value):
            encoded = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def _json_error(self, status, message):
            encoded = json.dumps({"error": message}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def _events(self, query):
            params = parse_qs(query)
            supplied = (
                self.headers.get("Last-Event-ID") or params.get("after", ["0"])[0]
            )
            try:
                after = max(0, int(supplied))
            except ValueError:
                after = 0
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            try:
                while True:
                    events = live_run.events_after(after)
                    if not events:
                        self.wfile.write(b": keepalive\n\n")
                    for event in events:
                        self.wfile.write(
                            f"id: {event['seq']}\ndata: {json.dumps(event)}\n\n".encode()
                        )
                        after = event["seq"]
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                return

    return LocalHandler


def bind_dashboard(handler_class, port: int | None):
    requested_port = 8765 if port is None else port
    try:
        return ThreadingHTTPServer(("127.0.0.1", requested_port), handler_class)
    except OSError as error:
        if error.errno != errno.EADDRINUSE:
            raise
        if port is not None:
            raise SystemExit(
                f"Port {port} is already in use. Choose another --port or omit it for an automatic free port."
            ) from None
        return ThreadingHTTPServer(("127.0.0.1", 0), handler_class)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("serve", "refresh"))
    parser.add_argument("--port", type=int, default=None,
                        help="Use a specific port (default: 8765, then any free port)")
    args = parser.parse_args()
    env = dict(load_settings())
    if args.command == "serve":
        env["STORE_BACKEND"] = "sqlite"
    env.setdefault("STORE_BACKEND", "sqlite")
    raw_store = open_store(env)
    if args.command == "refresh":
        print(
            json.dumps(
                run_local_roles(
                    env,
                    progress=lambda stage, message: print(
                        f"[{stage}] {message}", flush=True
                    ),
                ),
                indent=2,
            )
        )
        return
    env["LOCAL_MODE"] = "1"
    env["DASHBOARD_SECRET"] = secrets.token_hex(32)
    env["DAILY_FUNCTION"] = "local"
    live_run = LiveRun()
    apply_run = LiveRun()
    store = ObservedStore(raw_store, apply_run)
    backfill_application_history(store)
    for queued_item in queue_records(store):
        if queued_item.get("status") == "working":
            fields = {key: value for key, value in queued_item.items() if key not in ("kind", "id")}
            fields.update(status="queued", detail="Interrupted by restart; ready to resume")
            store.put(QUEUE_KIND, queued_item["id"], fields)
    sync_application_run(apply_run, store)
    handler_class = make_handler(
        env, store, LocalTasks(env, store, live_run), live_run, apply_run
    )
    server = bind_dashboard(handler_class, args.port)
    actual_port = server.server_address[1]
    print(f"Dashboard: http://127.0.0.1:{actual_port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
