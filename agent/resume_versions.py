"""Immutable snapshots of the exact uploaded resume selected for an application."""

import hashlib
from datetime import UTC, datetime


def snapshot_uploaded(store, role, resume):
    content = resume["content"]
    digest = hashlib.sha256(content.encode()).hexdigest()[:16]
    version_id = f"{role['id']}:{digest}"
    existing = store.get("resume_version", version_id)
    if existing:
        return existing
    record = {"role_id": role["id"], "company": role["company"], "title": role["title"],
              "filename": resume.get("filename", "resume.pdf"),
              "format": resume.get("format", "pdf"), "file_base64": content,
              "created_at": datetime.now(UTC).isoformat(), "source": "uploaded"}
    store.put("resume_version", version_id, record)
    return {"id": version_id, **record}
