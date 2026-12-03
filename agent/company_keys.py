"""Stable company identifiers shared by tracking and dashboard controls."""

import re

_COMPANY_NOISE = re.compile(
    r"\b(pvt|private|ltd|limited|inc|llp|llc|corp|corporation|co|india|group|and|the|"
    r"technologies|technology|solutions|services|software|systems)\b"
)
ALIASES = {
    "ltm": "ltimindtree", "ltmindtree": "ltimindtree", "lti": "ltimindtree",
    "jpmorgan": "jpmorganchase", "jpmc": "jpmorganchase",
    "bnymellon": "bny", "purestorage": "everpure",
}


def company_key(name: str) -> str:
    """Normalize common suffixes and known aliases to one company key."""
    text = re.sub(r"\(.*?\)", " ", name.lower())
    text = text.rpartition(" for ")[2]
    text = re.sub(r"[^a-z0-9 ]", " ", text)
    core = _COMPANY_NOISE.sub(" ", text).split()
    key = "".join(core or text.split())
    return ALIASES.get(key, key)
