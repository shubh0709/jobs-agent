



def ask(**changes):
    record = {
        "person": "Asha Rao",
        "company": "Acme",
        "role": "Backend Engineer",
        "status": "asked",
    }
    return {
        **record,
        "on": "2026-11-10",
        "touched": "2026-11-10",
        "profile_url": "",
        **changes,
    }








