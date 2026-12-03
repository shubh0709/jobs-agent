"""Runtime services used by the local company search and application dashboard."""

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from agent.careers import (companies_from_file, discover_companies, managed_companies,
                           open_roles, read_roles)
from agent.store import open_store

ROOT = Path(__file__).resolve().parent.parent
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
    ),
    "Accept-Language": "en",
    "Accept-Encoding": "gzip, deflate",
}


def run_local_roles(
    env: Mapping[str, str],
    now: datetime | None = None,
    progress: Callable[[str, str], None] | None = None,
    store=None,
) -> dict[str, Any]:
    """Discover public career feeds and persist their open roles locally."""
    now = now or datetime.now(UTC)
    store = store or open_store(env)
    with httpx.Client(follow_redirects=True, timeout=20, headers=HEADERS) as http:
        companies = managed_companies(store, companies_from_file(ROOT / "companies.toml"))
        if progress:
            progress("setup", f"Loaded {len(companies)} active companies")
        discover_companies(http, store, companies, now.date(), dry_run=False, progress=progress)
        read = read_roles(http, store, now.date(), dry_run=False, now=now, progress=progress)
    status = store.get("status", "latest") or {}
    store.put("status", "latest", {**{k: v for k, v in status.items()
                                      if k not in ("kind", "id")},
                                    "previous_roles_checked_at": status.get("roles_checked_at", ""),
                                    "roles_checked_at": now.isoformat()})
    return {
        "date": now.date().isoformat(),
        "companies_read": len(read["per_company"]),
        "open_roles": len(open_roles(read["roles"], now.date())),
        "new_roles": len(read["new"]),
        "feed_errors": read["errors"],
        "actions": 0,
    }
