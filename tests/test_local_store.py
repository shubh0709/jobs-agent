from agent.store import SqlStore, open_store


def test_sqlite_records_persist_across_store_instances(tmp_path):
    path = str(tmp_path / "jobs.sqlite")
    first = open_store({"STORE_BACKEND": "sqlite", "SQLITE_PATH": path})
    assert isinstance(first, SqlStore)
    assert first.add_if_new("role", "a", {"title": "Engineer", "score": 1.5})
    assert not first.add_if_new("role", "a", {"title": "Changed"})

    second = open_store({"STORE_BACKEND": "sqlite", "SQLITE_PATH": path})
    assert second.get("role", "a") == {
        "kind": "role",
        "id": "a",
        "title": "Engineer",
        "score": 1.5,
    }
    second.put("role", "b", {"title": "Designer"})
    assert [r["id"] for r in first.list("role")] == ["a", "b"]
    first.delete("role", "a")
    assert second.get("role", "a") is None
