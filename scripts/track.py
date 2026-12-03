"""Bring applications and contacts up to date from Gmail.

    uv run python scripts/track.py --days 20                 # dry run: saves nothing
    uv run python scripts/track.py --days 20 --save          # saves the records
    uv run python scripts/track.py --days 2 --save --sheet   # and rewrites the sheet tabs

Every run writes a full report to data/tracker_report.json (gitignored) and prints a summary.
--sheet rewrites the Pipeline and Recruiters tabs of the sheet named by SHEET_ID.
"""

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from googleapiclient.discovery import build

from agent.auth import refreshed_credentials
from agent.extract import build_extractor
from agent.gmail_client import GmailClient
from agent.llm import build_llm
from agent.pipeline import run_tracker
from agent.schemas import Email
from agent.settings import load_settings
from agent.sheet_view import sync_tabs
from agent.sheets_client import SheetsClient
from agent.store import open_store

REPORT = ROOT / "data" / "tracker_report.json"
MAIL_CACHE = ROOT / "data" / "mail_cache.json"


class CachedGmail:
    """For tuning rules and prompts: fetch a query's mail once, then reuse it from a local
    gitignored file. Delete the file (or drop --cache) to read fresh mail."""

    def __init__(self, client: GmailClient) -> None:
        self._client = client

    def fetch_query(self, query: str, max_results: int = 5000) -> list[Email]:
        if MAIL_CACHE.exists():
            cached = json.loads(MAIL_CACHE.read_text())
            if cached["query"] == query:
                print(f"using {len(cached['emails'])} cached mails from {MAIL_CACHE}")
                return [Email.model_validate(item) for item in cached["emails"]]
        emails = self._client.fetch_query(query, max_results)
        MAIL_CACHE.parent.mkdir(exist_ok=True)
        payload = {
            "query": query,
            "emails": [e.model_dump(mode="json") for e in emails],
        }
        MAIL_CACHE.write_text(json.dumps(payload, ensure_ascii=False))
        return emails


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=2)
    parser.add_argument(
        "--save", action="store_true", help="save records (default: dry run)"
    )
    parser.add_argument(
        "--sheet", action="store_true", help="rewrite the Pipeline and Recruiters tabs"
    )
    parser.add_argument(
        "--cache",
        action="store_true",
        help="reuse fetched mail from data/ (for tuning)",
    )
    args = parser.parse_args()

    env = load_settings()
    if args.sheet and not env.get("SHEET_ID", "").strip():
        sys.exit("Set SHEET_ID in .env to use --sheet")
    credentials = refreshed_credentials(env)
    service = build("gmail", "v1", credentials=credentials)
    client = GmailClient(service)
    summary = run_tracker(
        CachedGmail(client) if args.cache else client,
        build_extractor(build_llm(env), env.get("OWNER_NAME", "")),
        open_store(env),
        days=args.days,
        now=datetime.now(UTC),
        dry_run=not args.save,
    )

    pairs = summary.pop("pairs")
    summary.pop("emails")
    summary.pop("emails")
    summary["model"] = (
        env["BEDROCK_MODEL_ID"]
        if env.get("MODEL_PROVIDER") == "bedrock"
        else env.get("OPENAI_MODEL", "gpt-4.1-mini")
    )
    summary["judged"] = [
        {
            "from": email.sender_address,
            "subject": email.subject[:100],
            **facts.model_dump(),
        }
        for email, facts in pairs
    ]
    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text(json.dumps(summary, indent=2, ensure_ascii=False))

    apps, contacts = summary["applications"], summary["contacts"]
    print(f"{'DRY RUN' if summary['dry_run'] else 'SAVED'} with {summary['model']}")
    print(f"fetched {summary['fetched']} mails: {summary['buckets']}")
    print(
        f"model read {summary['read_by_model']}, hiring-related {summary['hiring_related']}; "
        f"{len(apps)} applications, {len(contacts)} contacts"
    )
    print(f"full report: {REPORT}")

    if args.sheet:
        sheets = build("sheets", "v4", credentials=credentials)
        counts = sync_tabs(
            SheetsClient(sheets, env["SHEET_ID"].strip()), apps, contacts
        )
        print(f"sheet tabs rewritten: {counts}")


if __name__ == "__main__":
    main()
