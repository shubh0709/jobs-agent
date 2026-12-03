"""Persistent, content-free diagnostics for the local resume pipeline."""

import json
import threading
from datetime import UTC, datetime
from pathlib import Path


LOG_PATH = Path(__file__).resolve().parent.parent / "data" / "resume-tailoring.jsonl"
_LOCK = threading.Lock()


def record(role_id: str, stage: str, **details) -> None:
    """Record decisions and sizes without storing a resume, JD, answer, or model output."""
    event = {"at": datetime.now(UTC).isoformat(), "role_id": role_id,
             "stage": stage, **details}
    try:
        with _LOCK:
            LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with LOG_PATH.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
            LOG_PATH.chmod(0o600)
    except OSError:
        # A diagnostic failure must never prevent a resume from being generated.
        pass
