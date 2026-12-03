"""Store your resume text for the resume-suggestion feature. YOU run it.

    uv run python scripts/push_resume.py              # reads resume.txt in this folder
    uv run python scripts/push_resume.py path/to.txt

resume.txt is plain text (gitignored). Leave out your phone and email: the model does not need
them. The text is saved in the configured store (SQLite, PostgreSQL, or DynamoDB).
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.settings import load_settings
from agent.store import open_store


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "resume.txt"
    if not path.exists():
        sys.exit(f"Not found: {path}")
    text = path.read_text().strip()
    if len(text) < 500:
        sys.exit("That file looks too short to be a resume.")
    open_store(load_settings()).put("profile", "resume", {"text": text})
    print(f"Stored {len(text)} characters of resume text.")


if __name__ == "__main__":
    main()
