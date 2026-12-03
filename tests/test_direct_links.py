import pytest

from agent.direct_links import add_links
from tests.test_dashboard import call, signed_in


def test_direct_link_is_stable_and_visible_after_feed_refresh(store):
    url = "https://careers.example.com/jobs/42"
    first = add_links(store, [url])[0]
    assert add_links(store, [url + "#apply"]) == [first]
    store.put("role", "feed", {"company": "Feed", "title": "Engineer",
              "url": "https://feed.example/jobs/1", "last_seen": "2099-01-01"})
    import json
    roles = json.loads(call(store, "GET", "/api/roles", cookie=signed_in())["body"])["roles"]
    assert first in {role["id"] for role in roles}


@pytest.mark.parametrize("url", ["file:///etc/passwd", "http://localhost/apply",
                                     "http://127.0.0.1/apply", "https://user:pass@example.com/apply"])
def test_direct_link_rejects_non_public_targets(store, url):
    with pytest.raises(ValueError):
        add_links(store, [url])
