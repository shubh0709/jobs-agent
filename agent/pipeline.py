"""The tracker run: Gmail -> buckets -> model -> application and contact records.

Dependencies (Gmail client, extractor chain, store) are passed in, so tests use fakes and a
laptop run and a Lambda run share this code. A dry run reads everything and saves nothing.
"""

from collections import Counter
from datetime import datetime
from typing import Any

from langchain_core.runnables import Runnable

from agent.extract import FAILED, extract_many
from agent.store import ID, KIND, Store
from agent.tracker import belongs, merge_applications, merge_contacts
from agent.triage import Bucket, bucket_of

APPLICATION, CONTACT, PROCESSED = "application", "contact", "processed"


def _by_id(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {
        record[ID]: {k: v for k, v in record.items() if k not in (KIND, ID)}
        for record in records
    }


def run_tracker(
    client,
    extractor: Runnable,
    store: Store,
    *,
    days: int,
    now: datetime,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Read the last `days` days of mail and bring applications and contacts up to date."""
    emails = client.fetch_query(f"newer_than:{days}d -in:drafts -in:chats")
    buckets = {email.id: bucket_of(email) for email in emails}
    sent = [email for email in emails if buckets[email.id] == Bucket.SENT]
    processed = _by_id(store.list(PROCESSED))
    fresh = [
        email
        for email in emails
        if buckets[email.id] == Bucket.CANDIDATE and email.id not in processed
    ]

    facts = extract_many(fresh, extractor)
    # Mail the model could not answer for is left out, and not marked as read, so the next run
    # tries it again.
    pairs = [
        (email, fact)
        for email, fact in zip(fresh, facts, strict=True)
        if fact is not FAILED
    ]
    applications = merge_applications(_by_id(store.list(APPLICATION)), pairs, sent, now)
    contacts = merge_contacts(_by_id(store.list(CONTACT)), pairs)

    placed = {
        event["email_id"] for app in applications.values() for event in app["events"]
    }
    # Hiring mail that could not be tied to any company: reported, never silently dropped.
    unplaced = [
        {
            "from": email.sender_address,
            "subject": email.subject[:100],
            "kind": fact.kind,
        }
        for email, fact in pairs
        if belongs(email, fact) and fact.kind != "other" and email.id not in placed
    ]

    if not dry_run:
        for key, application in applications.items():
            store.put(APPLICATION, key, application)
        for address, contact in contacts.items():
            store.put(CONTACT, address, contact)
        for email, fact in pairs:
            store.add_if_new(
                PROCESSED,
                email.id,
                {"at": now.isoformat(), "hiring": fact.is_hiring_related},
            )

    return {
        "dry_run": dry_run,
        "fetched": len(emails),
        "buckets": dict(Counter(bucket.value for bucket in buckets.values())),
        "read_by_model": len(fresh),
        "hiring_related": sum(fact.is_hiring_related for fact in facts),
        "model_failed": len(fresh) - len(pairs),
        "unplaced": unplaced,
        "applications": applications,
        "contacts": contacts,
        "pairs": pairs,
        "emails": emails,
    }
