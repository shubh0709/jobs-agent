from agent.discover import (
    detect,
)


class Page:
    def __init__(self, text="", url=None, status=200, payload=None):
        self.text, self.url, self.status_code, self._payload = (
            text,
            url,
            status,
            payload,
        )

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class FakeWeb:
    """A tiny web: address -> Page. Anything else is a 404."""

    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def get(self, url, params=None):
        self.asked.append(url)
        page = self.pages.get(url)
        if page is None:
            return Page(status=404, url=url)
        if isinstance(page, Exception):
            raise page
        page.url = page.url or url
        return page

    def post(self, url, json=None):
        return self.get(url)




def test_greenhouse_is_recognised_in_links_embeds_and_api_calls():
    for text in [
        '<a href="https://boards.greenhouse.io/databricks/jobs/123">',
        '<a href="https://job-boards.greenhouse.io/databricks">',
        '<script src="https://boards.greenhouse.io/embed/job_board/js?for=databricks">',
        'fetch("https://boards-api.greenhouse.io/v1/boards/databricks/jobs")',
    ]:
        assert detect(text) == {"system": "greenhouse", "board": "databricks"}, text






































# ---- feeds the fake web can serve, so discovery can test what it finds ----

LEVER = "https://api.lever.co/v0/postings/{}"
GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/{}/jobs"
ASHBY = "https://api.ashbyhq.com/posting-api/job-board/{}"


def lever_feed(place="Pune, India", count=1):
    jobs = [
        {"id": str(n), "text": "Engineer", "categories": {"location": place}}
        for n in range(count)
    ]
    return Page(payload=jobs)


def greenhouse_feed(place="Pune, India", count=1):
    jobs = [
        {"id": n, "title": "Engineer", "location": {"name": place}}
        for n in range(count)
    ]
    return Page(payload={"jobs": jobs})


def workday_feed(total):
    return Page(payload={"total": total, "jobPostings": []})


def workday_api(tenant, site, shard="wd5"):
    return f"https://{tenant}.{shard}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs"






























