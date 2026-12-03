from pathlib import Path

from agent.profile import Profile, load_templates

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = load_templates(ROOT / "templates.toml")
ME = Profile(
    name="Dev Kumar",
    phone="9000000001",
    resume_url="https://example.com/cv",
    years_experience="5+",
    pitch="backend work in Java",
    notice="can join from 8 December",
    location="Pune",
    college="Example Institute",
)


def action(kind, **more):
    base = {
        "key": "k",
        "type": kind,
        "company": "Acme",
        "what": "Backend Engineer; Other Role",
        "why": "",
        "contact": "asha@acme.com",
        "link": "https://acme.example/job/1",
    }
    return {**base, **more}
























