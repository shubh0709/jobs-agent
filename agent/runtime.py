"""Build the real dependencies of the daily run from settings. Used by the scripts and Lambda."""

import tomllib
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from googleapiclient.discovery import build

from agent.auth import refreshed_credentials
from agent.careers import companies_from_file
from agent.extract import build_extractor
from agent.gmail_client import GmailClient
from agent.job import run_daily
from agent.job import run_roles as roles_only
from agent.job_details import MAX_CHARS, MIN_USEFUL_CHARS, describe
from agent.llm import build_llm
from agent.profile import Profile, load_templates
from agent.sheets_client import SheetsClient
from agent.store import open_store
from agent.tailor import build_tailor, suggest

ROOT = Path(__file__).resolve().parent.parent
# A plain browser identity: some careers sites refuse clients that do not look like one. Plain
# gzip only: newer encodings fail to decode when requests run on several threads.
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
    ),
    "Accept-Language": "en",
    "Accept-Encoding": "gzip, deflate",
}


def profile_from(env: Mapping[str, str], root: Path = ROOT) -> Profile | None:
    """The owner's profile: from the PROFILE_TOML setting (deployed) or profile.toml (laptop)."""
    text = env.get("PROFILE_TOML", "").strip()
    file = root / "profile.toml"
    if not text and file.exists():
        text = file.read_text()
    return Profile(**tomllib.loads(text)) if text else None


def create_draft(
    env: Mapping[str, str], key: str, store=None, gmail=None
) -> dict[str, Any]:
    """Put the stored draft for one of today's actions into the owner's Gmail Drafts.

    Never raises for an action that cannot be drafted: the dashboard shows the reason.
    """
    store = store or open_store(env)
    snapshot = store.get("today", "latest") or {"actions": []}
    action = next((a for a in snapshot["actions"] if a["key"] == key), None)
    if action is None:
        return {"ok": False, "error": "That action is no longer in today's list."}
    if not action.get("draft") or not action.get("to") or not action.get("thread_id"):
        return {"ok": False, "error": "This action has no draft or nobody to write to."}
    if gmail is None:
        credentials = refreshed_credentials(env)
        gmail = GmailClient(
            build("gmail", "v1", credentials=credentials, cache_discovery=False)
        )
    draft_id = gmail.create_reply_draft(
        action["thread_id"], action["to"], action["draft"]
    )
    return {"ok": True, "draft_id": draft_id, "to": action["to"]}


def suggest_tweaks(
    env: Mapping[str, str],
    role_id: str,
    description: str = "",
    store=None,
    http=None,
    tailor=None,
) -> dict[str, Any]:
    """Resume suggestions for one stored role. Saved after the first time, so asking again for
    the same role costs nothing. `description` lets the owner paste the text when the job's own
    page could not be read. Never raises for a job that cannot be handled."""
    store = store or open_store(env)
    saved = store.get("tailor", role_id)
    if saved and not description:
        return {
            "ok": True,
            **{k: v for k, v in saved.items() if k not in ("kind", "id")},
        }
    role, resume = store.get("role", role_id), store.get("profile", "resume")
    if role is None:
        return {"ok": False, "error": "That role is no longer in the list."}
    if not resume or not resume.get("text"):
        return {
            "ok": False,
            "error": "No resume is stored yet: run scripts/push_resume.py.",
        }
    if not description:
        if http is None:
            with httpx.Client(
                follow_redirects=True, timeout=20, headers=HEADERS
            ) as client:
                description = describe(client, role)
        else:
            description = describe(http, role)
    if len(description) < MIN_USEFUL_CHARS:
        return {
            "ok": False,
            "needs_description": True,
            "error": "The job description could not be read. Paste it below and try again.",
        }
    tailor = tailor or build_tailor(build_llm(env))
    result = suggest(
        tailor, resume["text"], role["title"], role["company"], description[:MAX_CHARS]
    )
    store.put("tailor", role_id, result)
    return {"ok": True, **result}


def run_roles(env: Mapping[str, str], now: datetime | None = None) -> dict[str, Any]:
    """The career-sites-only run, with real dependencies."""
    credentials = refreshed_credentials(env)
    with httpx.Client(follow_redirects=True, timeout=20, headers=HEADERS) as http:
        return roles_only(
            http=http,
            store=open_store(env),
            sheets=SheetsClient(
                build("sheets", "v4", credentials=credentials, cache_discovery=False),
                env["SHEET_ID"].strip(),
            ),
            now=now or datetime.now(UTC),
            profile=profile_from(env),
            templates=load_templates(ROOT / "templates.toml"),
        )


def run(env: Mapping[str, str], now: datetime | None = None) -> dict[str, Any]:
    credentials = refreshed_credentials(env)
    with httpx.Client(follow_redirects=True, timeout=20, headers=HEADERS) as http:
        return run_daily(
            gmail=GmailClient(
                build("gmail", "v1", credentials=credentials, cache_discovery=False)
            ),
            extractor=build_extractor(build_llm(env), env.get("OWNER_NAME", "")),
            http=http,
            store=open_store(env),
            sheets=SheetsClient(
                build("sheets", "v4", credentials=credentials, cache_discovery=False),
                env["SHEET_ID"].strip(),
            ),
            now=now or datetime.now(UTC),
            profile=profile_from(env),
            templates=load_templates(ROOT / "templates.toml"),
            extra_companies=companies_from_file(ROOT / "companies.toml"),
        )
