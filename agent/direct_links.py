"""Turn pasted job links into persistent roles for the local Chrome queue."""

import hashlib
import ipaddress
from datetime import UTC, datetime
from urllib.parse import urlsplit, urlunsplit


def add_links(store, links: list[str]) -> list[str]:
    if not isinstance(links, list) or len(links) > 1000:
        raise ValueError("Enter up to 1000 job links.")
    existing = {record.get("url"): record["id"] for record in store.list("role")}
    ids = []
    for raw in links:
        if not isinstance(raw, str) or len(raw) > 2000:
            raise ValueError("Each job link must be a URL under 2,000 characters.")
        parts = urlsplit(raw.strip())
        host = (parts.hostname or "").lower()
        if parts.scheme not in ("http", "https") or not host or parts.username or parts.password:
            raise ValueError("Enter an HTTP or HTTPS job link without credentials.")
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if host == "localhost" or host.endswith(".localhost") or "." not in host:
                raise ValueError("Job links must use public websites.") from None
        else:
            if not address.is_global:
                raise ValueError("Job links must use public websites.")
        url = urlunsplit((parts.scheme, parts.netloc.lower(), parts.path, parts.query, ""))
        role_id = existing.get(url) or "direct:" + hashlib.sha256(url.encode()).hexdigest()[:24]
        if role_id not in ids:
            if not store.get("role", role_id):
                now = datetime.now(UTC).isoformat()
                store.put("role", role_id, {"company": host, "title": "Direct job link",
                          "url": url, "source": "direct", "tier": "", "location": "",
                          "posted": "", "last_seen": now[:10], "first_seen_at": now,
                          "searched_at": now})
            ids.append(role_id)
    return ids
