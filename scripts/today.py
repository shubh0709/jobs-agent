"""Build today's action list from the stored applications and roles, and write the Today tab.

    uv run python scripts/today.py            # dry run: prints the list
    uv run python scripts/today.py --sheet    # records what you ticked as done, rewrites the tab

Run scripts/track.py and scripts/careers.py read first so the records are current.
"""

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from googleapiclient.discovery import build

from agent.auth import refreshed_credentials
from agent.drafts import add_drafts
from agent.job import DONE_KIND, refresh_today
from agent.profile import load_templates
from agent.runtime import profile_from
from agent.settings import load_settings
from agent.sheets_client import SheetsClient
from agent.store import ID, KIND, open_store
from agent.today import build_actions


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sheet", action="store_true", help="rewrite the Today tab")
    args = parser.parse_args()
    env = load_settings()
    store, today = open_store(env), date.today()
    profile = profile_from(env)
    templates = load_templates(ROOT / "templates.toml")
    if profile is None:
        print("No profile.toml: copy profile.example.toml to get drafts.")

    if args.sheet:
        credentials = refreshed_credentials(env)
        sheets = SheetsClient(
            build("sheets", "v4", credentials=credentials), env["SHEET_ID"].strip()
        )
        actions = refresh_today(store, sheets, today, profile, templates)
    else:
        records = lambda kind: {
            r[ID]: {k: v for k, v in r.items() if k not in (KIND, ID)}
            for r in store.list(kind)
        }
        done = set(records(DONE_KIND))
        actions = build_actions(records("application"), records("role"), today, done)
        if profile:
            names = {a: c.get("name", "") for a, c in records("contact").items()}
            actions = add_drafts(actions, profile, templates, names)
    for a in actions:
        print(
            f"{a['priority']:2d} {a['type'][:13]:13s} {a['company'][:22]:22s} {a['what'][:44]:44s}"
        )
    with_draft = sum(bool(a.get("draft")) for a in actions)
    print(f"{len(actions)} actions ({with_draft} with a draft)")
    if args.sheet:
        print("Today tab rewritten")


if __name__ == "__main__":
    main()
