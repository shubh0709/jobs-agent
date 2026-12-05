"""The owner's standard details and message templates, loaded from local TOML files."""

import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a misspelt key is an error, not ignored

    name: str
    phone: str = ""
    resume_url: str = ""
    linkedin_url: str = ""
    years_experience: str = ""
    pitch: str = ""
    notice: str = ""
    expected_ctc: str = ""
    location: str = ""
    college: str = ""
    past_employers: list[str] = []  # for finding former colleagues at a company


def load_profile(path: Path) -> Profile:
    with path.open("rb") as file:
        return Profile(**tomllib.load(file))


def load_templates(path: Path) -> dict[str, str]:
    with path.open("rb") as file:
        return {name: text.strip() for name, text in tomllib.load(file).items()}
