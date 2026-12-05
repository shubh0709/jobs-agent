"""Thin wrapper around the Gmail API.

The Google `service` object is injected so tests can pass a fake and never touch a real account.
Nothing here prints or logs message content.
"""

import base64
from datetime import UTC, datetime
from email.message import EmailMessage
from html.parser import HTMLParser

from agent.schemas import Email

# The most body text kept per email. Long enough for a whole job-alert digest; each use
# (model prompt, parsers) takes what it needs.
BODY_PREVIEW_CHARS = 12000
PAGE_SIZE = 100
# Gmail rate-limits bursts of message reads (403/429). Google's client retries with backoff
# when execute() is given num_retries, so a large fetch slows down instead of crashing.
READ_RETRIES = 5


_BLOCK_TAGS = frozenset(
    [
        "p",
        "div",
        "br",
        "tr",
        "td",
        "th",
        "li",
        "ul",
        "ol",
        "table",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "section",
        "article",
        "header",
        "footer",
    ]
)


class _TextExtractor(HTMLParser):
    """Collects visible text from HTML, skipping <script>/<style>."""

    def __init__(self) -> None:
        super().__init__()
        self.chunks: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in _BLOCK_TAGS:
            self.chunks.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag in _BLOCK_TAGS:
            self.chunks.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.chunks.append(data)


def _strip_html(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html)
    # One line per block of the page, so that a list of items in a mail can still be told apart.
    lines = (" ".join(line.split()) for line in " ".join(parser.chunks).split("\n"))
    return "\n".join(line for line in lines if line)


def _decode(data: str) -> str:
    padded = data + "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(padded).decode("utf-8", errors="replace")


def _find_part(part: dict, mime: str) -> str | None:
    """Depth-first search for the first part of `mime` type that has body data."""
    if part.get("mimeType") == mime and part.get("body", {}).get("data"):
        return _decode(part["body"]["data"])
    for child in part.get("parts", []):
        found = _find_part(child, mime)
        if found is not None:
            return found
    return None


def _extract_body(payload: dict) -> str:
    plain = _find_part(payload, "text/plain")
    if plain is not None:
        return plain.strip()[:BODY_PREVIEW_CHARS]
    html = _find_part(payload, "text/html")
    if html is not None:
        return _strip_html(html)[:BODY_PREVIEW_CHARS]
    return ""


def _received_at(message: dict) -> datetime | None:
    """Gmail's own arrival time (internalDate, milliseconds since epoch), as UTC."""
    millis = message.get("internalDate")
    if millis is None:
        return None
    return datetime.fromtimestamp(int(millis) / 1000, tz=UTC)


def message_to_email(message: dict) -> Email:
    """Convert a Gmail API `format=full` message dict into our Email model."""
    payload = message.get("payload", {})
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
    return Email(
        id=message["id"],
        thread_id=message["threadId"],
        sender=headers.get("from", ""),
        subject=headers.get("subject", ""),
        body_preview=_extract_body(payload),
        list_unsubscribe="list-unsubscribe" in headers,
        label_ids=message.get("labelIds", []),
        received_at=_received_at(message),
    )


class GmailClient:
    def __init__(self, service) -> None:
        self._service = service

    def _list_message_ids(self, max_results: int, **query) -> list[str]:
        """Message ids matching `query` (messages.list kwargs), following pagination."""
        ids: list[str] = []
        page_token = None
        while len(ids) < max_results:
            response = (
                self._service.users()
                .messages()
                .list(
                    userId="me",
                    maxResults=min(PAGE_SIZE, max_results - len(ids)),
                    pageToken=page_token,
                    **query,
                )
                .execute(num_retries=READ_RETRIES)
            )
            ids.extend(m["id"] for m in response.get("messages", []))
            page_token = response.get("nextPageToken")
            if not page_token:
                break
        return ids[:max_results]

    def _get_emails(self, ids: list[str]) -> list[Email]:
        return [
            message_to_email(
                self._service.users()
                .messages()
                .get(userId="me", id=mid, format="full")
                .execute(num_retries=READ_RETRIES)
            )
            for mid in ids
        ]

    def fetch_recent(self, days: int, max_results: int = 100) -> list[Email]:
        """Inbox mail from the last `days` days, newest first, at most `max_results`."""
        ids = self._list_message_ids(max_results, q=f"in:inbox newer_than:{days}d")
        return self._get_emails(ids[:max_results])

    def fetch_since(self, since: datetime, max_results: int = 500) -> list[Email]:
        """Every message that arrived after `since` (UTC), wherever it is filed.

        Not limited to the inbox: mail may already have been labelled and moved out. Mail you
        sent and drafts are excluded because they never belong in a digest. `after:` takes an
        exact epoch second, unlike `newer_than:` which only counts whole days.
        """
        query = f"after:{int(since.timestamp())} -in:sent -in:drafts"
        ids = self._list_message_ids(max_results, q=query)
        return self._get_emails(ids[:max_results])

    def fetch_query(self, query: str, max_results: int = 5000) -> list[Email]:
        """Every message matching a Gmail search query, newest first. Includes sent mail if the
        query does: a message you sent carries the SENT label (`Email.is_sent`)."""
        return self._get_emails(self._list_message_ids(max_results, q=query))

    def create_reply_draft(self, thread_id: str, to: str, text: str) -> str:
        """Put a reply in the owner's Drafts, inside an existing thread, and return its id.

        A draft only: nothing is sent. The reply carries the thread's subject and the id of its
        latest message, so mail programs show it as part of the same conversation.
        """
        thread = (
            self._service.users()
            .threads()
            .get(
                userId="me",
                id=thread_id,
                format="metadata",
                metadataHeaders=["Subject", "Message-ID"],
            )
            .execute(num_retries=READ_RETRIES)
        )
        headers = {
            h["name"].lower(): h["value"]
            for h in thread["messages"][-1].get("payload", {}).get("headers", [])
        }
        subject = " ".join(headers.get("subject", "").split())
        message = EmailMessage()
        message["To"] = to
        message["Subject"] = (
            subject if subject.lower().startswith("re:") else f"Re: {subject}"
        )
        if headers.get("message-id"):
            message["In-Reply-To"] = headers["message-id"]
            message["References"] = headers["message-id"]
        message.set_content(text)
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
        draft = (
            self._service.users()
            .drafts()
            .create(userId="me", body={"message": {"raw": raw, "threadId": thread_id}})
            .execute()
        )
        return draft["id"]
