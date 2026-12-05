"""Load local settings for a laptop run.

Settings live in a gitignored `.env` file (see `.env.example`). The Google sign-in token lives in
a gitignored `token.json` written by `scripts/sign_in.py`; it is read into GOOGLE_TOKEN_JSON here
so the rest of the code only ever looks at settings. Values already present in the environment
win, so a deployed run can supply everything without any files.
"""

import os
from collections.abc import MutableMapping
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
TOKEN_SETTING = "GOOGLE_TOKEN_JSON"


def load_settings(
    root: Path = ROOT, env: MutableMapping[str, str] = os.environ
) -> MutableMapping[str, str]:
    for name, value in dotenv_values(root / ".env").items():
        if value is not None and name not in env:
            env[name] = value
    token_file = root / "token.json"
    if not env.get(TOKEN_SETTING) and token_file.exists():
        env[TOKEN_SETTING] = token_file.read_text()
    return env
