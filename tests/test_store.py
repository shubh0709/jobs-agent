import boto3
import pytest
from moto import mock_aws

from agent.store import Store, create_table, open_store


@pytest.fixture
def store(monkeypatch):
    # moto fakes DynamoDB in memory: no real table, no real credentials, no network.
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        resource = boto3.resource("dynamodb", region_name="ap-south-1")
        yield Store(create_table(resource, "jobs-test"))


def test_a_record_can_be_saved_and_read_back(store):
    store.put("contact", "a@example.com", {"name": "Asha", "company": "Acme"})
    assert store.get("contact", "a@example.com") == {
        "kind": "contact",
        "id": "a@example.com",
        "name": "Asha",
        "company": "Acme",
    }


def test_a_missing_record_is_none(store):
    assert store.get("contact", "nobody") is None


def test_put_replaces_the_whole_record(store):
    store.put("role", "r1", {"title": "Engineer", "location": "Pune"})
    store.put("role", "r1", {"title": "Senior Engineer"})
    assert store.get("role", "r1") == {
        "kind": "role",
        "id": "r1",
        "title": "Senior Engineer",
    }


def test_list_returns_one_kind_only_ordered_by_id(store):
    store.put("role", "b", {"title": "B"})
    store.put("role", "a", {"title": "A"})
    store.put("contact", "c", {"name": "C"})
    assert [r["id"] for r in store.list("role")] == ["a", "b"]


def test_list_of_an_unused_kind_is_empty(store):
    assert store.list("action") == []


def test_add_if_new_creates_once_and_never_overwrites(store):
    assert store.add_if_new("processed", "email-1", {"at": "2026-11-14"}) is True
    assert store.add_if_new("processed", "email-1", {"at": "2026-11-15"}) is False
    assert store.get("processed", "email-1")["at"] == "2026-11-14"


def test_the_same_id_under_two_kinds_is_two_records(store):
    assert store.add_if_new("role", "x", {"n": 1}) is True
    assert store.add_if_new("contact", "x", {"n": 2}) is True


def test_numbers_nested_values_and_flags_survive_the_round_trip(store):
    data = {
        "priority": 3,
        "score": 0.75,
        "done": False,
        "tags": ["a", "b"],
        "history": [{"stage": "applied", "round": 1}],
        "note": None,
    }
    store.put("action", "act-1", data)
    saved = store.get("action", "act-1")
    assert saved == {"kind": "action", "id": "act-1", **data}
    assert isinstance(saved["priority"], int)
    assert isinstance(saved["score"], float)
    assert saved["done"] is False


def test_delete_removes_the_record(store):
    store.put("action", "act-1", {"type": "follow_up"})
    store.delete("action", "act-1")
    assert store.get("action", "act-1") is None


def test_a_record_needs_a_kind_and_an_id(store):
    with pytest.raises(ValueError, match="kind and an id"):
        store.put("", "x", {})
    with pytest.raises(ValueError, match="kind and an id"):
        store.put("role", "", {})


def test_a_record_cannot_carry_its_own_kind_or_id(store):
    with pytest.raises(ValueError, match="set by the store"):
        store.put("role", "r1", {"id": "other"})


def test_list_follows_pages(store):
    # Each record is large enough that 30 of them exceed one 1 MB query page.
    for n in range(30):
        store.put("role", f"r{n:02d}", {"blob": "x" * 50_000})
    assert len(store.list("role")) == 30


def test_open_store_names_missing_settings():
    with pytest.raises(ValueError, match="JOBS_TABLE"):
        open_store({"AWS_REGION": "ap-south-1"})
