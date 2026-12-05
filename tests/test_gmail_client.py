import base64
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

from agent.gmail_client import BODY_PREVIEW_CHARS, GmailClient, message_to_email


def b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode()


def make_message(
    mid="m1",
    headers=None,
    body_parts=None,
    mime="text/plain",
    data="hello",
    labels=None,
    internal_date=None,
) -> dict:
    headers = headers or [
        {"name": "From", "value": "Shop <deals@shop.com>"},
        {"name": "Subject", "value": "50% off"},
    ]
    payload = {"headers": headers, "mimeType": mime, "body": {"data": b64(data)}}
    if body_parts is not None:
        payload = {
            "headers": headers,
            "mimeType": "multipart/alternative",
            "parts": body_parts,
        }
    message = {
        "id": mid,
        "threadId": f"t-{mid}",
        "labelIds": labels or ["INBOX"],
        "payload": payload,
    }
    if internal_date is not None:
        message["internalDate"] = internal_date
    return message


def test_message_to_email_reads_headers_ids_and_labels():
    msg = make_message(labels=["INBOX", "UNREAD", "STARRED"])
    email = message_to_email(msg)
    assert email.id == "m1"
    assert email.thread_id == "t-m1"
    assert email.sender == "Shop <deals@shop.com>"
    assert email.subject == "50% off"
    assert email.body_preview == "hello"
    assert email.is_starred and email.is_unread
    assert email.list_unsubscribe is False


def test_header_names_are_matched_case_insensitively_and_unsubscribe_detected():
    headers = [
        {"name": "from", "value": "a@b.com"},
        {"name": "SUBJECT", "value": "hi"},
        {"name": "List-Unsubscribe", "value": "<mailto:u@b.com>"},
    ]
    email = message_to_email(make_message(headers=headers))
    assert email.sender == "a@b.com"
    assert email.subject == "hi"
    assert email.list_unsubscribe is True


def test_missing_subject_becomes_empty_string():
    email = message_to_email(
        make_message(headers=[{"name": "From", "value": "a@b.com"}])
    )
    assert email.subject == ""


def test_plain_text_part_is_preferred_in_multipart_messages():
    parts = [
        {"mimeType": "text/html", "body": {"data": b64("<p>html version</p>")}},
        {"mimeType": "text/plain", "body": {"data": b64("plain version")}},
    ]
    assert (
        message_to_email(make_message(body_parts=parts)).body_preview == "plain version"
    )


def test_nested_multipart_body_is_found():
    inner = {
        "mimeType": "multipart/alternative",
        "parts": [{"mimeType": "text/plain", "body": {"data": b64("deep text")}}],
    }
    email = message_to_email(make_message(body_parts=[inner]))
    assert email.body_preview == "deep text"


def test_html_only_body_has_tags_stripped():
    parts = [
        {"mimeType": "text/html", "body": {"data": b64("<p>Pay <b>Rs 500</b></p>")}}
    ]
    assert message_to_email(make_message(body_parts=parts)).body_preview == "Pay Rs 500"


def test_message_without_body_gives_empty_preview():
    msg = make_message(body_parts=[{"mimeType": "image/png", "body": {"size": 5}}])
    assert message_to_email(msg).body_preview == ""


def test_very_long_body_is_capped():
    long_body = "x" * (BODY_PREVIEW_CHARS + 5_000)
    assert len(message_to_email(make_message(data=long_body)).body_preview) == (
        BODY_PREVIEW_CHARS
    )


# ---- GmailClient with a fake Google service (no network) ----


def fake_service(list_pages: list[dict], messages: dict[str, dict], labels=None):
    service = MagicMock()
    msgs = service.users.return_value.messages.return_value
    msgs.list.return_value.execute.side_effect = list_pages
    msgs.get.side_effect = lambda **kw: SimpleNamespace(
        execute=lambda **_: messages[kw["id"]]
    )
    service.users.return_value.labels.return_value.list.return_value.execute.return_value = {
        "labels": labels or []
    }
    return service


def test_fetch_recent_builds_inbox_query_and_returns_emails():
    service = fake_service(
        [{"messages": [{"id": "a"}, {"id": "b"}]}],
        {"a": make_message("a"), "b": make_message("b")},
    )
    emails = GmailClient(service).fetch_recent(days=3)
    assert [e.id for e in emails] == ["a", "b"]
    msgs = service.users.return_value.messages.return_value
    assert msgs.list.call_args.kwargs["q"] == "in:inbox newer_than:3d"
    assert msgs.list.call_args.kwargs["userId"] == "me"
    assert msgs.get.call_args.kwargs["format"] == "full"


def test_fetch_recent_follows_pagination():
    service = fake_service(
        [
            {"messages": [{"id": "a"}], "nextPageToken": "p2"},
            {"messages": [{"id": "b"}]},
        ],
        {"a": make_message("a"), "b": make_message("b")},
    )
    assert [e.id for e in GmailClient(service).fetch_recent(days=1)] == ["a", "b"]


def test_fetch_recent_stops_at_max_results():
    service = fake_service(
        [{"messages": [{"id": "a"}, {"id": "b"}, {"id": "c"}]}],
        {k: make_message(k) for k in "abc"},
    )
    assert [e.id for e in GmailClient(service).fetch_recent(days=1, max_results=2)] == [
        "a",
        "b",
    ]


def test_fetch_recent_with_empty_inbox_returns_empty_list():
    service = fake_service([{}], {})
    assert GmailClient(service).fetch_recent(days=1) == []


def test_received_at_comes_from_gmail_internal_date_in_utc():
    email = message_to_email(make_message(internal_date="1700000000000"))
    assert email.received_at == datetime(2023, 11, 14, 22, 13, 20, tzinfo=UTC)


def test_missing_internal_date_gives_no_received_at():
    assert message_to_email(make_message()).received_at is None


def recording_service(pages, messages):
    """Like fake_service, but remembers the kwargs every execute() call received."""
    service = MagicMock()
    calls: list[dict] = []
    msgs = service.users.return_value.messages.return_value

    def list_execute(**kw):
        calls.append(kw)
        return pages.pop(0)

    msgs.list.return_value.execute.side_effect = list_execute
    msgs.get.side_effect = lambda **kw: SimpleNamespace(
        execute=lambda **ekw: (calls.append(ekw), messages[kw["id"]])[1]
    )
    return service, calls


def test_fetch_recent_asks_google_to_retry_when_rate_limited():
    service, calls = recording_service(
        [{"messages": [{"id": "m1"}, {"id": "m2"}]}],
        {"m1": make_message("m1"), "m2": make_message("m2")},
    )
    GmailClient(service).fetch_recent(days=3)
    assert len(calls) == 3  # one list call + two message reads
    assert all(c.get("num_retries", 0) >= 3 for c in calls)


SINCE = datetime(2023, 11, 14, 22, 13, 20, tzinfo=UTC)  # epoch 1700000000


def test_fetch_since_asks_gmail_for_everything_after_that_moment():
    service = fake_service(
        [{"messages": [{"id": "a"}, {"id": "b"}]}],
        {"a": make_message("a"), "b": make_message("b")},
    )
    emails = GmailClient(service).fetch_since(SINCE)
    assert [e.id for e in emails] == ["a", "b"]
    msgs = service.users.return_value.messages.return_value
    query = msgs.list.call_args.kwargs["q"]
    assert "after:1700000000" in query
    assert "-in:sent" in query and "-in:drafts" in query  # only mail that arrived
    assert "in:inbox" not in query.replace("-in:", "")  # not just the inbox tab
    assert msgs.get.call_args.kwargs["format"] == "full"


def test_fetch_since_stops_at_max_results():
    pages = [{"messages": [{"id": str(i)} for i in range(5)]}]
    messages = {str(i): make_message(str(i)) for i in range(5)}
    emails = GmailClient(fake_service(pages, messages)).fetch_since(
        SINCE, max_results=3
    )
    assert [e.id for e in emails] == ["0", "1", "2"]


def test_fetch_since_with_no_mail_returns_an_empty_list():
    assert GmailClient(fake_service([{}], {})).fetch_since(SINCE) == []


def test_fetch_query_passes_the_search_through_and_returns_emails():
    service = fake_service(
        [{"messages": [{"id": "a"}, {"id": "b"}]}],
        {"a": make_message("a"), "b": make_message("b")},
    )
    emails = GmailClient(service).fetch_query("newer_than:20d -in:drafts")
    assert [e.id for e in emails] == ["a", "b"]
    msgs = service.users.return_value.messages.return_value
    assert msgs.list.call_args.kwargs["q"] == "newer_than:20d -in:drafts"


def test_mail_the_owner_sent_is_marked_by_its_sent_label():
    sent = message_to_email({**make_message("a"), "labelIds": ["SENT"]})
    received = message_to_email({**make_message("b"), "labelIds": ["INBOX"]})
    assert (sent.is_sent, received.is_sent) == (True, False)


def test_the_client_has_no_way_to_send_mail_or_change_labels():
    forbidden = ("send", "label", "modify", "trash", "delete")
    names = [name for name in dir(GmailClient) if not name.startswith("__")]
    assert [n for n in names if any(word in n for word in forbidden)] == []


def test_a_reply_draft_is_created_inside_the_thread_and_nothing_is_sent():
    import email

    service = MagicMock()
    users = service.users.return_value
    users.threads.return_value.get.return_value.execute.return_value = {
        "messages": [
            {"payload": {"headers": [{"name": "Subject", "value": "Old"}]}},
            {
                "payload": {
                    "headers": [
                        {"name": "Subject", "value": "Interview for Backend Engineer"},
                        {"name": "Message-ID", "value": "<abc@mail.acme.com>"},
                    ]
                }
            },
        ]
    }
    users.drafts.return_value.create.return_value.execute.return_value = {"id": "d1"}

    draft_id = GmailClient(service).create_reply_draft(
        "t1", "asha@acme.com", "Hi Asha,\nAny update?"
    )
    assert draft_id == "d1"
    body = users.drafts.return_value.create.call_args.kwargs["body"]
    assert body["message"]["threadId"] == "t1"
    sent = email.message_from_bytes(base64.urlsafe_b64decode(body["message"]["raw"]))
    assert sent["To"] == "asha@acme.com"
    assert sent["Subject"] == "Re: Interview for Backend Engineer"
    assert sent["In-Reply-To"] == sent["References"] == "<abc@mail.acme.com>"
    assert "Any update?" in sent.get_payload()
    users.messages.return_value.send.assert_not_called()
    users.drafts.return_value.send.assert_not_called()


def test_html_mail_keeps_one_line_per_piece_of_text():
    from agent.gmail_client import _strip_html

    html = "<div><p>Software  <b>Engineer</b></p><p>Acme</p><style>p{}</style><td> Apply here </td></div>"
    assert _strip_html(html) == "Software Engineer\nAcme\nApply here"
