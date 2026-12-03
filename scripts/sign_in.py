"""One-time Google sign-in. Run it yourself: it opens a browser and writes token.json.

    uv run python scripts/sign_in.py [path/to/credentials.json]

The OAuth client file defaults to the sibling email-agent project's. The token is saved next to
this project (gitignored, readable only by you) and grants exactly the permissions in
agent/auth.py: read mail and Drive documents, create drafts, edit sheets.
"""

import sys
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.auth import SCOPES

DEFAULT_CLIENT_FILE = ROOT.parent / "email-agent" / "credentials.json"
TOKEN = ROOT / "token.json"


def main() -> None:
    client_file = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_CLIENT_FILE
    if not client_file.exists():
        sys.exit(f"OAuth client file not found: {client_file}")
    flow = InstalledAppFlow.from_client_secrets_file(str(client_file), SCOPES)
    # access_type=offline + prompt=consent make Google return a long-lived refresh token.
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    TOKEN.write_text(creds.to_json())
    TOKEN.chmod(0o600)
    print(f"Signed in. Token saved to {TOKEN} (gitignored).")


if __name__ == "__main__":
    main()
