from agent.discover import (
    crawl,
    detect,
    detect_all,
    detect_unsupported,
    discover,
    job_links,
    probe,
    slugs_for,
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


def test_workday_is_recognised_in_its_address_forms():
    expected = {
        "system": "workday",
        "host": "broadcom.wd1.myworkdayjobs.com",
        "tenant": "broadcom",
        "site": "External_Career",
    }
    assert detect("https://broadcom.wd1.myworkdayjobs.com/External_Career") == expected
    assert detect(
        "https://broadcom.wd1.myworkdayjobs.com/en-US/External_Career/job/x"
    ) == (expected)
    api = (
        "https://broadcom.wd1.myworkdayjobs.com/wday/cxs/broadcom/External_Career/jobs"
    )
    assert detect(api) == expected


def test_greenhouse_is_recognised_in_links_embeds_and_api_calls():
    for text in [
        '<a href="https://boards.greenhouse.io/databricks/jobs/123">',
        '<a href="https://job-boards.greenhouse.io/databricks">',
        '<script src="https://boards.greenhouse.io/embed/job_board/js?for=databricks">',
        'fetch("https://boards-api.greenhouse.io/v1/boards/databricks/jobs")',
    ]:
        assert detect(text) == {"system": "greenhouse", "board": "databricks"}, text


def test_lever_ashby_and_smartrecruiters_are_recognised():
    assert detect("https://jobs.lever.co/Sprinto/abc") == {
        "system": "lever",
        "board": "Sprinto",
    }
    assert detect("https://jobs.ashbyhq.com/ramp") == {
        "system": "ashby",
        "board": "ramp",
    }
    assert detect("https://careers.smartrecruiters.com/Visa") == {
        "system": "smartrecruiters",
        "board": "Visa",
    }


def test_a_page_with_no_fingerprint_gives_nothing():
    assert detect("<html>We are hiring! Email us.</html>") is None
    assert detect_unsupported("<html>We are hiring!</html>") == ""


def test_systems_we_cannot_read_yet_are_still_named():
    assert detect_unsupported("https://jpmc.fa.oraclecloud.com/hcmUI/x") == "oracle"
    assert detect_unsupported("<script src='https://cdn.phenompeople.com/a.js'>") == (
        "phenom"
    )


def test_job_links_prefer_search_pages_and_skip_noise():
    html = """
      <a href="/about">About us</a>
      <a href="/careers/search">Search jobs</a>
      <a href="/careers/life">Life at Acme careers</a>
      <a href="https://www.linkedin.com/company/acme/jobs">Jobs on LinkedIn</a>
      <a href="/privacy">Privacy for job applicants</a>
      <a href="mailto:jobs@acme.com">Email jobs</a>
      <a href="https://acme.wd1.myworkdayjobs.com/External">View open positions</a>
    """
    assert job_links(html, "https://www.acme.com/careers") == [
        "https://acme.wd1.myworkdayjobs.com/External",
        "https://www.acme.com/careers/search",
        "https://www.acme.com/careers/life",
    ]


def test_crawl_reports_an_unsupported_system_when_that_is_all_it_finds():
    web = FakeWeb(
        {
            "https://acme.com/careers": Page(
                "<a href='https://acme.fa.oraclecloud.com/x'>x</a>"
            )
        }
    )
    assert crawl(web, "https://acme.com/careers") == {
        "system": "oracle",
        "found_at": "https://acme.com/careers",
    }


def test_crawl_of_a_dead_or_broken_site_is_unknown_not_an_error():
    assert crawl(FakeWeb({}), "https://gone.example") == {
        "system": "unknown",
        "reached": False,
    }
    broken = FakeWeb({"https://x.example": ConnectionError("refused")})
    assert crawl(broken, "https://x.example") == {"system": "unknown", "reached": False}


def test_crawl_stops_after_a_fixed_number_of_pages():
    pages = {
        f"https://acme.com/jobs/{n}": Page(
            "".join(f'<a href="/jobs/{m}">Open positions {m}</a>' for m in range(40))
        )
        for n in range(40)
    }
    pages["https://acme.com/careers"] = pages["https://acme.com/jobs/0"]
    web = FakeWeb(pages)
    assert crawl(web, "https://acme.com/careers")["system"] == "unknown"
    assert len(web.asked) <= 7


def test_slugs_are_made_from_the_company_name():
    assert slugs_for("Palo Alto Networks") == [
        "paloaltonetworks",
        "palo-alto-networks",
        "palo",
    ]
    assert slugs_for("Elastic (Elasticsearch)") == ["elastic"]
    assert slugs_for("Coupa Software") == ["coupa"]


def test_discover_keeps_the_unsupported_system_when_the_name_guess_fails():
    web = FakeWeb({"https://acme.com/careers": Page("see https://acme.icims.com/jobs")})
    assert discover(web, "Acme", "https://acme.com/careers")["system"] == "icims"


def test_oracle_is_recognised_with_its_address_and_site_name():
    link = "https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/job/1"
    assert detect(f'<a href="{link}">Apply</a>') == {
        "system": "oracle",
        "host": "jpmc.fa.oraclecloud.com",
        "site": "CX_1001",
    }


def test_oracle_behind_a_companys_own_address_takes_the_site_from_the_page_address():
    text = (
        "https://careers.oracle.com/en/sites/jobsearch/jobs\n"
        "<script>var api='https://eeho.fa.us2.oraclecloud.com/hcmRestApi'</script>"
    )
    assert detect(text) == {
        "system": "oracle",
        "host": "eeho.fa.us2.oraclecloud.com",
        "site": "jobsearch",
    }


def test_an_oracle_address_alone_is_not_enough_to_read_the_feed():
    text = "https://acme.com/careers\n<img src='https://x.fa.oraclecloud.com/logo.png'>"
    assert detect(text) is None
    assert detect_unsupported(text) == "oracle"


def test_a_sheet_address_that_loads_is_not_second_guessed():
    web = FakeWeb(
        {
            "https://acme.com/careers": Page("<html>Join us</html>"),
            "https://www.acme.com/careers": Page(
                '<a href="https://jobs.lever.co/other">x</a>'
            ),
        }
    )
    assert discover(web, "Acme", "https://acme.com/careers")["system"] == "unknown"
    assert "https://www.acme.com/careers" not in web.asked


def test_a_guessed_address_that_loads_but_shows_nothing_is_remembered_as_the_start():
    web = FakeWeb({"https://www.acme.com/careers": Page("<html>Join us</html>")})
    found = discover(web, "Acme")
    assert found == {
        "system": "unknown",
        "reached": True,
        "start_url": "https://www.acme.com/careers",
    }


def test_eightfold_is_recognised_with_its_address_and_company_domain():
    text = "https://eaton.eightfold.ai/careers\n<script>var cfg={domain: 'eaton.com'}</script>"
    assert detect(text) == {
        "system": "eightfold",
        "base": "https://eaton.eightfold.ai",
        "domain": "eaton.com",
    }
    assert detect("see https://acme.eightfold.ai/careers")["domain"] == "acme.com"


def test_eightfold_shared_and_sandbox_addresses_are_not_a_company_site():
    assert (
        detect("https://app.eightfold.ai/x https://hp-sandbox.eightfold.ai/y") is None
    )


def test_known_big_companies_skip_the_search_entirely():
    web = FakeWeb({})
    assert discover(web, "Amazon", "https://www.amazon.jobs/") == {
        "system": "amazon",
        "known": True,
    }
    assert discover(web, "Microsoft")["domain"] == "microsoft.com"
    assert web.asked == []


def test_javascript_near_the_word_domain_is_not_taken_as_a_company_domain():
    text = "https://acme.eightfold.ai/careers\n<script>domain = document.location.host</script>"
    assert detect(text)["domain"] == "acme.com"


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


def test_crawl_finds_the_system_on_the_first_page_and_confirms_it_has_jobs():
    web = FakeWeb(
        {
            "https://acme.com/careers": Page(
                '<a href="https://jobs.lever.co/acme">Jobs</a>'
            ),
            LEVER.format("acme"): lever_feed(count=3),
        }
    )
    assert crawl(web, "https://acme.com/careers") == {
        "system": "lever",
        "board": "acme",
        "feed_jobs": 3,
        "found_at": "https://acme.com/careers",
    }


def test_crawl_follows_a_job_link_when_the_first_page_shows_nothing():
    web = FakeWeb(
        {
            "https://acme.com/careers": Page(
                '<a href="/careers/search">Search jobs</a>'
            ),
            "https://acme.com/careers/search": Page(
                '<script src="https://boards.greenhouse.io/embed/job_board/js?for=acme">'
            ),
            GREENHOUSE.format("acme"): greenhouse_feed(),
        }
    )
    found = crawl(web, "https://acme.com/careers")
    assert (found["system"], found["board"]) == ("greenhouse", "acme")
    assert found["found_at"] == "https://acme.com/careers/search"


def test_crawl_uses_the_final_address_after_a_redirect():
    web = FakeWeb(
        {
            "https://acme.com/careers": Page(
                "<html></html>",
                url="https://acme.wd5.myworkdayjobs.com/en-US/AcmeCareers",
            ),
            workday_api("acme", "AcmeCareers"): workday_feed(40),
        }
    )
    assert crawl(web, "https://acme.com/careers")["site"] == "AcmeCareers"


def test_of_several_feeds_on_a_page_the_one_with_the_most_jobs_is_chosen():
    page = """
      <a href="https://acme.wd5.myworkdayjobs.com/uni">University hiring</a>
      <a href="https://acme.wd5.myworkdayjobs.com/Ext">All open positions</a>
    """
    web = FakeWeb(
        {
            "https://acme.com/careers": Page(page),
            workday_api("acme", "uni"): workday_feed(0),
            workday_api("acme", "Ext"): workday_feed(250),
        }
    )
    found = crawl(web, "https://acme.com/careers")
    assert (found["site"], found["feed_jobs"]) == ("Ext", 250)


def test_a_feed_with_no_jobs_is_rejected_and_the_search_goes_on():
    web = FakeWeb(
        {
            "https://acme.com/careers": Page(
                '<a href="https://jobs.lever.co/acme-old">Jobs</a>'
                '<a href="/careers/search">Search open positions</a>'
            ),
            LEVER.format("acme-old"): lever_feed(count=0),
            "https://acme.com/careers/search": Page(
                '<a href="https://jobs.ashbyhq.com/acme">Apply</a>'
            ),
            ASHBY.format("acme"): Page(
                payload={"jobs": [{"id": "1", "title": "Engineer"}]}
            ),
        }
    )
    assert crawl(web, "https://acme.com/careers")["system"] == "ashby"


def test_a_page_whose_only_feed_is_empty_or_unreachable_finds_nothing():
    web = FakeWeb(
        {
            "https://acme.com/careers": Page(
                '<a href="https://jobs.lever.co/acme">Jobs</a>'
            )
        }
    )
    assert crawl(web, "https://acme.com/careers") == {
        "system": "unknown",
        "reached": True,
    }


def test_a_guessed_feed_is_accepted_only_if_it_has_a_job_in_india():
    indian = FakeWeb({GREENHOUSE.format("acme"): greenhouse_feed("Bengaluru, India")})
    assert probe(indian, "Acme") == {
        "system": "greenhouse",
        "board": "acme",
        "guessed": True,
    }
    elsewhere = FakeWeb(
        {GREENHOUSE.format("acme"): greenhouse_feed("Bossier City, Louisiana")}
    )
    assert probe(elsewhere, "Acme") is None


def test_probe_falls_through_to_the_next_system_and_ignores_empty_boards():
    web = FakeWeb(
        {
            GREENHOUSE.format("acme"): greenhouse_feed(count=0),
            LEVER.format("acme"): lever_feed("Remote (India)"),
        }
    )
    assert probe(web, "Acme") == {"system": "lever", "board": "acme", "guessed": True}


def test_discover_prefers_the_site_and_falls_back_to_the_name():
    site = FakeWeb(
        {
            "https://acme.com/careers": Page(
                '<a href="https://jobs.ashbyhq.com/acme">Jobs</a>'
            ),
            ASHBY.format("acme"): Page(
                payload={"jobs": [{"id": "1", "title": "Engineer"}]}
            ),
        }
    )
    assert discover(site, "Acme", "https://acme.com/careers")["system"] == "ashby"

    name_only = FakeWeb({LEVER.format("acme"): lever_feed()})
    assert discover(name_only, "Acme")["system"] == "lever"

    nothing = FakeWeb({})
    assert discover(nothing, "Acme", "https://acme.com/careers") == {
        "system": "unknown",
        "reached": False,
    }


def test_without_a_working_address_obvious_ones_are_tried_from_the_name():
    web = FakeWeb(
        {
            "https://careers.acme.com": Page(
                '<a href="https://acme.wd5.myworkdayjobs.com/AcmeJobs">Search jobs</a>'
            ),
            workday_api("acme", "AcmeJobs"): workday_feed(12),
        }
    )
    found = discover(web, "Acme")
    assert (found["system"], found["site"], found["guessed"]) == (
        "workday",
        "AcmeJobs",
        True,
    )
    assert web.asked[:2] == ["https://www.acme.com/careers", "https://careers.acme.com"]


def test_a_dead_sheet_address_also_falls_back_to_obvious_ones():
    web = FakeWeb(
        {
            "https://www.acme.com/careers": Page(
                '<a href="https://jobs.lever.co/acme">Jobs</a>'
            ),
            LEVER.format("acme"): lever_feed(),
        }
    )
    assert (
        discover(web, "Acme", "https://old.acme.example/careers")["system"] == "lever"
    )


def test_every_distinct_feed_on_a_page_is_listed_once():
    text = (
        "https://acme.wd5.myworkdayjobs.com/uni https://acme.wd5.myworkdayjobs.com/Ext "
        "https://acme.wd5.myworkdayjobs.com/en-US/Ext/job/1 https://jobs.lever.co/acme"
    )
    assert [
        (r["system"], r.get("site") or r.get("board")) for r in detect_all(text)
    ] == [
        ("workday", "uni"),
        ("workday", "Ext"),
        ("lever", "acme"),
    ]


def test_pages_can_come_from_a_browser_while_feeds_are_tested_over_http():
    # The plain site shows nothing; the browser's rendering reveals the feed the page calls.
    http = FakeWeb(
        {
            "https://acme.com/careers": Page("<html><div id=app></div></html>"),
            workday_api("acme", "Ext"): workday_feed(120),
        }
    )
    browser = FakeWeb(
        {
            "https://acme.com/careers": Page(
                "<html>rendered</html>\nhttps://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Ext/jobs"
            )
        }
    )
    assert crawl(http, "https://acme.com/careers")["system"] == "unknown"
    found = discover(http, "Acme", "https://acme.com/careers", pages_from=browser)
    assert (found["system"], found["site"], found["feed_jobs"]) == (
        "workday",
        "Ext",
        120,
    )
    assert browser.asked == ["https://acme.com/careers"]


def test_the_page_limit_can_be_lowered_for_slow_browser_runs():
    pages = {
        f"https://acme.com/jobs/{n}": Page(
            "".join(f'<a href="/jobs/{m}">Open positions {m}</a>' for m in range(9))
        )
        for n in range(9)
    }
    pages["https://acme.com/careers"] = pages["https://acme.com/jobs/0"]
    web = FakeWeb(pages)
    crawl(web, "https://acme.com/careers", max_pages=3)
    assert len(web.asked) == 3


def test_known_recipes_are_complete_enough_to_read():
    from agent.discover import KNOWN
    from agent.feeds import can_read

    assert all(can_read(recipe) for recipe in KNOWN.values())
    assert discover(FakeWeb({}), "Deutsche Bank")["site"] == "DBWebsite"
    assert discover(FakeWeb({}), "VMware")["tenant"] == "broadcom"
