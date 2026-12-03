import base64
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock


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




SINCE = datetime(2023, 11, 14, 22, 13, 20, tzinfo=UTC)  # epoch 1700000000
















