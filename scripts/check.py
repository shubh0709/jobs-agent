"""Check each real service this project depends on. Changes nothing except one test record,
which it deletes again.

    uv run python scripts/check.py            # all checks
    uv run python scripts/check.py store llm  # only the named ones (store, llm, gmail)
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.settings import load_settings


def check_store(env) -> str:
    from agent.store import open_store

    store = open_store(env)
    store.put("check", "ping", {"ok": True, "n": 1})
    saved = store.get("check", "ping")
    store.delete("check", "ping")
    if saved != {"kind": "check", "id": "ping", "ok": True, "n": 1}:
        raise RuntimeError(f"unexpected record read back: {saved}")
    return f"wrote, read and deleted a record in {env['JOBS_TABLE']}"


def check_llm(env) -> str:
    from agent.llm import build_llm

    reply = build_llm(env).invoke("Reply with the single word: ready")
    model = (
        env.get("BEDROCK_MODEL_ID")
        if env.get("MODEL_PROVIDER") == "bedrock"
        else env.get("OPENAI_MODEL", "gpt-4.1-mini")
    )
    return f"{model} replied: {str(reply.content).strip()[:60]!r}"


def check_gmail(env) -> str:
    from googleapiclient.discovery import build

    from agent.auth import refreshed_credentials
    from agent.gmail_client import GmailClient

    service = build("gmail", "v1", credentials=refreshed_credentials(env))
    emails = GmailClient(service).fetch_recent(days=2, max_results=5)
    lines = [f"    - {email.subject[:70]}" for email in emails]
    return "\n".join([f"read {len(emails)} recent emails:", *lines])


CHECKS = {"store": check_store, "llm": check_llm, "gmail": check_gmail}


def main() -> None:
    env = load_settings()
    names = sys.argv[1:] or list(CHECKS)
    failed = False
    for name in names:
        try:
            print(f"OK   {name}: {CHECKS[name](env)}")
        # Deliberately broad: report every check, then exit non-zero.
        except Exception as error:  # noqa: BLE001
            failed = True
            print(f"FAIL {name}: {type(error).__name__}: {error}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
