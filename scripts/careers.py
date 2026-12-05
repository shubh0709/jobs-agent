"""Find each company's hiring system, and read fresh roles from the ones that can be read.

    uv run python scripts/careers.py discover --tier A           # dry run: saves nothing
    uv run python scripts/careers.py discover --save             # all tiers, save recipes
    uv run python scripts/careers.py read --days 30              # dry run
    uv run python scripts/careers.py read --days 30 --save --sheet

`discover` reads the sheet's Companies tab and skips companies it already has a recipe for
(--redo looks again). `read` uses the saved recipes. Reports go to data/ (gitignored).
"""

import argparse
import json
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import httpx
from googleapiclient.discovery import build

from agent.auth import refreshed_credentials
from agent.careers import (
    TIERS,
    companies_from_file,
    companies_from_tab,
    discover_companies,
    merge_companies,
    open_roles,
    read_roles,
)
from agent.feeds import can_read
from agent.settings import load_settings
from agent.sheet_view import sync_roles
from agent.sheets_client import SheetsClient
from agent.store import open_store

DATA = ROOT / "data"
# A plain browser identity: some careers sites refuse clients that do not look like one.
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
    ),
    "Accept-Language": "en",
    # Plain gzip only: newer encodings fail to decode when requests run on several threads.
    "Accept-Encoding": "gzip, deflate",
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["discover", "read"])
    parser.add_argument("--tier", default=",".join(TIERS), help="e.g. A or A,B")
    parser.add_argument("--days", type=int, default=30, help="read: newest N days only")
    parser.add_argument(
        "--show-days",
        type=int,
        default=7,
        help="read: the Roles tab shows roles posted in the newest N days",
    )
    parser.add_argument(
        "--redo", action="store_true", help="discover: look again at all"
    )
    parser.add_argument(
        "--browser",
        action="store_true",
        help="discover: load pages in a real browser, only for companies with no readable feed",
    )
    parser.add_argument(
        "--save", action="store_true", help="save records (default: dry run)"
    )
    parser.add_argument(
        "--sheet", action="store_true", help="read: rewrite the Roles tab"
    )
    args = parser.parse_args()
    tiers = tuple(t.strip().upper() for t in args.tier.split(",") if t.strip())

    env = load_settings()
    store = open_store(env)
    today = date.today()
    DATA.mkdir(exist_ok=True)
    needs_sheet = args.command == "discover" or args.sheet
    if needs_sheet and not env.get("SHEET_ID", "").strip():
        sys.exit("Set SHEET_ID in .env")
    sheets = (
        SheetsClient(
            build("sheets", "v4", credentials=refreshed_credentials(env)),
            env["SHEET_ID"].strip(),
        )
        if needs_sheet
        else None
    )
    label = "SAVED" if args.save else "DRY RUN"

    with httpx.Client(follow_redirects=True, timeout=20, headers=HEADERS) as http:
        if args.command == "discover":
            everyone = merge_companies(
                companies_from_tab(sheets.read_tab("Companies")),
                companies_from_file(ROOT / "companies.toml"),
            )
            companies = [c for c in everyone if c["tier"] in tiers]
            if args.browser:
                from agent.browser_pages import BrowserPages

                known = {r["id"]: r for r in store.list("company")}
                companies = [
                    c
                    for c in companies
                    if not can_read(known.get(c["key"], {}).get("recipe"))
                ]
                print(
                    f"Loading the careers pages of {len(companies)} companies in a browser..."
                )
                browser = BrowserPages()
                try:
                    records = discover_companies(
                        http,
                        store,
                        companies,
                        today,
                        redo=True,
                        dry_run=not args.save,
                        workers=1,
                        pages_from=browser,
                        max_pages=3,
                    )
                finally:
                    browser.close()
            else:
                records = discover_companies(
                    http, store, companies, today, redo=args.redo, dry_run=not args.save
                )
            (DATA / "companies_report.json").write_text(json.dumps(records, indent=1))
            systems = Counter(
                r.get("recipe", {}).get("system", "?") for r in records.values()
            )
            readable = sum(can_read(r.get("recipe")) for r in records.values())
            print(f"{label}: {len(records)} companies, {readable} readable")
            print("hiring systems:", dict(systems.most_common()))
            return

        summary = read_roles(
            http,
            store,
            today,
            tiers=tiers,
            max_age_days=args.days,
            dry_run=not args.save,
        )
    current = open_roles(summary["roles"], today)
    (DATA / "roles_report.json").write_text(
        json.dumps({**summary, "open": current}, indent=1, ensure_ascii=False)
    )
    print(
        f"{label}: read {len(summary['per_company'])} companies; "
        f"{len(current)} open relevant roles, {len(summary['new'])} new"
    )
    for name, error in summary["errors"].items():
        print(f"  feed error: {name}: {error}")
    since = (today - timedelta(days=args.show_days)).isoformat()
    recent = {
        role_id: role
        for role_id, role in current.items()
        if (role["posted"] or role["first_seen"]) >= since
    }
    print(f"posted in the last {args.show_days} days: {len(recent)}")
    if args.sheet:
        print(f"Roles tab rewritten: {sync_roles(sheets, recent)} rows")


if __name__ == "__main__":
    main()
