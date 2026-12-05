"""Load pages in a real (headless) browser, for careers sites that build themselves with
JavaScript. Laptop only: it is used for the occasional discovery run, never by the daily job.

`get(url)` answers like an HTTP client, but its `text` is the page as rendered plus every
address the page contacted while loading. A site that fetches its jobs from a hiring system in
the background gives that system away there, and the usual fingerprinting finds it.
"""

from types import SimpleNamespace

PAGE_TIMEOUT_MS = 20_000
SETTLE_MS = 2_500  # time for background requests to start after the page loads


class BrowserPages:
    def __init__(self) -> None:
        from playwright.sync_api import (
            sync_playwright,
        )  # imported late: a dev-only dependency

        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.launch(headless=True)
        self._context = self._browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
            ),
            locale="en-IN",
        )

    def get(self, url: str, params=None):
        page = self._context.new_page()
        contacted: list[str] = []
        page.on("request", lambda request: contacted.append(request.url))
        try:
            response = page.goto(
                url, timeout=PAGE_TIMEOUT_MS, wait_until="domcontentloaded"
            )
            page.wait_for_timeout(SETTLE_MS)
            status = response.status if response else 0
            text = page.content() + "\n" + "\n".join(dict.fromkeys(contacted))
            return SimpleNamespace(status_code=status, url=page.url, text=text)
        finally:
            page.close()

    def close(self) -> None:
        self._browser.close()
        self._playwright.stop()
