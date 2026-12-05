"""Fill message templates for Today's actions, and build LinkedIn search links. No model.

Nothing here contacts LinkedIn: the links are ordinary search addresses the owner opens in
their own browser.
"""

import re
from typing import Any
from urllib.parse import quote

from agent.profile import Profile

CONNECTION_NOTE_LIMIT = 300  # LinkedIn's limit for a connection note
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
# Which template answers which action. A Reply uses one only for recruiter outreach; other
# replies answer a specific question and are written by hand.
_TEMPLATE_FOR = {
    "Ask referral": "referral_known",
    "Find referrer": "connection_note",
    "Follow up": "follow_up",
}
_OUTREACH_STAGES = ("outreach", "application_received")


def first_name(name: str) -> str:
    """'Asha Rao' -> Asha; 'Rao, Asha' -> Asha; an address or nothing -> 'there'."""
    name = name.strip()
    if not name or "@" in name:
        return "there"
    if "," in name:
        name = name.split(",", 1)[1]
    words = [w for w in re.split(r"[\s.]+", name) if len(w) > 1 and w.lower() != "via"]
    return words[0].capitalize() if words else "there"


def fill(template: str, values: dict[str, str]) -> str:
    """The template with placeholders filled. A line is dropped when a placeholder on it has no
    value (for example "- Expected CTC: {expected_ctc}" with nothing in the profile)."""
    lines = []
    for line in template.splitlines():
        names = _PLACEHOLDER.findall(line)
        if any(not str(values.get(name, "")).strip() for name in names):
            continue
        lines.append(_PLACEHOLDER.sub(lambda match: str(values[match.group(1)]), line))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _values(
    action: dict[str, Any], profile: Profile, contact_name: str
) -> dict[str, str]:
    return {
        "first_name": first_name(contact_name),
        "company": action["company"],
        "role": action["what"].split(";")[0].strip() or "open",
        "link": action.get("link", ""),
        "me": profile.name,
        "yoe": profile.years_experience,
        "pitch": profile.pitch,
        "notice": profile.notice,
        "expected_ctc": profile.expected_ctc,
        "location": profile.location,
        "phone": profile.phone,
        "resume_url": profile.resume_url,
        "linkedin_url": profile.linkedin_url,
    }


def draft_for(
    action: dict[str, Any],
    profile: Profile,
    templates: dict[str, str],
    contact_name: str = "",
) -> str:
    """The ready-to-send message for an action, or "" when no template fits it."""
    kind = action["type"]
    name = _TEMPLATE_FOR.get(kind)
    if kind == "Reply" and action.get("stage") in _OUTREACH_STAGES:
        name = "reply_outreach"
    if not name or name not in templates:
        return ""
    values = _values(action, profile, contact_name)
    text = fill(templates[name], values)
    if name == "connection_note" and len(text) > CONNECTION_NOTE_LIMIT:
        # Shorten the role until the note fits; the role title is the only long part.
        over = len(text) - CONNECTION_NOTE_LIMIT
        values["role"] = values["role"][
            : max(10, len(values["role"]) - over - 1)
        ].rstrip(" ,-(")
        text = fill(templates[name], values)[:CONNECTION_NOTE_LIMIT]
    return text


_INDIA = quote('["102713980"]')  # LinkedIn's id for India as a place


def linkedin_links(
    company: str, college: str = "", past_employers: tuple[str, ...] | list[str] = ()
) -> str:
    """Search links for finding someone to ask at a company: one per line, label then address,
    warmest first. They are ordinary searches the owner opens; nothing is sent to anyone."""
    base = "https://www.linkedin.com/search/results"
    name = f'"{company}"'

    def people(words: str, more: str = "") -> str:
        return f"{base}/people/?keywords={quote(words)}{more}"

    links = [f"Already connected: {people(name, '&network=' + quote('["F"]'))}"]
    links += [
        f"Ex-{employer.strip()}: {people(name + ' "' + employer.strip() + '"')}"
        for employer in past_employers
        if employer.strip()
    ]
    if college.strip():
        links.append(f"Alumni: {people(name + ' ' + college.strip())}")
    links.append(
        f"Engineers there: {people(name + ' software engineer', '&geoUrn=' + _INDIA)}"
    )
    links.append(f"2nd-degree: {people(name, '&network=' + quote('["S"]'))}")
    past_week, newest = quote('"past-week"'), quote('"date_posted"')
    links.append(
        f"Hiring posts: {base}/content/?keywords={quote(name + ' hiring referral')}"
        f"&datePosted={past_week}&sortBy={newest}"
    )
    return "\n".join(links)


def add_drafts(
    actions: list[dict[str, Any]],
    profile: Profile,
    templates: dict[str, str],
    names: dict[str, str],
) -> list[dict[str, Any]]:
    """Each action with a `draft` and, for roles, `find_people` links and a `draft_after`. `names` maps a contact's
    email address to their name."""
    out = []
    for action in actions:
        contact = action.get("contact", "").split(";")[0].strip()
        contact_name = names.get(contact, contact)
        is_role = action["type"] in ("Ask referral", "Find referrer")
        out.append(
            {
                **action,
                "draft": draft_for(action, profile, templates, contact_name),
                # The fuller message for once a stranger has accepted the connection request.
                "draft_after": fill(
                    templates.get("referral_after_accept", ""),
                    _values(action, profile, contact_name),
                )
                if action["type"] == "Find referrer"
                else "",
                "find_people": linkedin_links(
                    action["company"], profile.college, profile.past_employers
                )
                if is_role
                else "",
            }
        )
    return out
