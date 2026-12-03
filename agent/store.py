"""Records in one DynamoDB table: the source of truth behind the sheet and the dashboard.

Every record has a `kind` (company, role, contact, application, action, processed) and an `id`
that is unique within its kind. The table's partition key is the kind and its sort key is the id,
so "all open actions" or "all contacts" is one cheap query. At this project's size (thousands of
records) one partition per kind is fine.

Records are plain JSON-style dicts. DynamoDB has no float type, so numbers are converted to
Decimal on the way in and back to int/float on the way out.
"""

import json
import os
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

KIND, ID = "kind", "id"


def _to_dynamo(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {key: _to_dynamo(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_to_dynamo(item) for item in value]
    return value


def _from_dynamo(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {key: _from_dynamo(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_from_dynamo(item) for item in value]
    return value


def _item(kind: str, record_id: str, data: Mapping[str, Any]) -> dict[str, Any]:
    if not kind or not record_id:
        raise ValueError("A record needs a kind and an id")
    if KIND in data or ID in data:
        raise ValueError("'kind' and 'id' are set by the store, not inside the record")
    return {KIND: kind, ID: record_id, **_to_dynamo(dict(data))}


def _record(item: Mapping[str, Any]) -> dict[str, Any]:
    return _from_dynamo(dict(item))


class Store:
    def __init__(self, table) -> None:
        self._table = table

    def put(self, kind: str, record_id: str, data: Mapping[str, Any]) -> None:
        """Create the record, or replace it completely if it exists."""
        self._table.put_item(Item=_item(kind, record_id, data))

    def add_if_new(self, kind: str, record_id: str, data: Mapping[str, Any]) -> bool:
        """Create the record only if no record has this kind and id. True when it was created."""
        try:
            self._table.put_item(
                Item=_item(kind, record_id, data),
                ConditionExpression="attribute_not_exists(#k)",
                ExpressionAttributeNames={"#k": KIND},
            )
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise
        return True

    def get(self, kind: str, record_id: str) -> dict[str, Any] | None:
        item = self._table.get_item(Key={KIND: kind, ID: record_id}).get("Item")
        return _record(item) if item else None

    def list(self, kind: str) -> list[dict[str, Any]]:
        """Every record of one kind, ordered by id."""
        query = {"KeyConditionExpression": Key(KIND).eq(kind)}
        records: list[dict[str, Any]] = []
        while True:
            page = self._table.query(**query)
            records.extend(_record(item) for item in page["Items"])
            if "LastEvaluatedKey" not in page:
                return records
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def delete(self, kind: str, record_id: str) -> None:
        self._table.delete_item(Key={KIND: kind, ID: record_id})


class SqlStore:
    """Persistent local or PostgreSQL records with the same operations as Store."""

    def __init__(self, location: str, postgres: bool = False) -> None:
        self.location = location
        self.postgres = postgres
        if not postgres:
            Path(location).parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS records ("
                "kind TEXT NOT NULL, id TEXT NOT NULL, data TEXT NOT NULL, "
                "PRIMARY KEY (kind, id))"
            )

    def _connect(self):
        if self.postgres:
            import psycopg

            return psycopg.connect(self.location)
        return sqlite3.connect(self.location)

    @property
    def _placeholder(self) -> str:
        return "%s" if self.postgres else "?"

    def put(self, kind: str, record_id: str, data: Mapping[str, Any]) -> None:
        record = _record(_item(kind, record_id, data))
        values = (kind, record_id, json.dumps(record, ensure_ascii=False))
        p = self._placeholder
        with closing(self._connect()) as connection, connection:
            connection.execute(
                f"INSERT INTO records (kind, id, data) VALUES ({p}, {p}, {p}) "
                "ON CONFLICT (kind, id) DO UPDATE SET data = excluded.data",
                values,
            )

    def add_if_new(self, kind: str, record_id: str, data: Mapping[str, Any]) -> bool:
        record = _record(_item(kind, record_id, data))
        p = self._placeholder
        with closing(self._connect()) as connection, connection:
            result = connection.execute(
                f"INSERT INTO records (kind, id, data) VALUES ({p}, {p}, {p}) "
                "ON CONFLICT (kind, id) DO NOTHING",
                (kind, record_id, json.dumps(record, ensure_ascii=False)),
            )
            return result.rowcount == 1

    def get(self, kind: str, record_id: str) -> dict[str, Any] | None:
        p = self._placeholder
        with closing(self._connect()) as connection, connection:
            found = connection.execute(
                f"SELECT data FROM records WHERE kind = {p} AND id = {p}",
                (kind, record_id),
            ).fetchone()
        return json.loads(found[0]) if found else None

    def list(self, kind: str) -> list[dict[str, Any]]:
        with closing(self._connect()) as connection, connection:
            found = connection.execute(
                f"SELECT data FROM records WHERE kind = {self._placeholder} ORDER BY id",
                (kind,),
            ).fetchall()
        return [json.loads(row[0]) for row in found]

    def delete(self, kind: str, record_id: str) -> None:
        p = self._placeholder
        with closing(self._connect()) as connection, connection:
            connection.execute(
                f"DELETE FROM records WHERE kind = {p} AND id = {p}",
                (kind, record_id),
            )


def create_table(resource, name: str):
    """Create the table with on-demand billing (no capacity to manage, pay per request)."""
    table = resource.create_table(
        TableName=name,
        KeySchema=[
            {"AttributeName": KIND, "KeyType": "HASH"},
            {"AttributeName": ID, "KeyType": "RANGE"},
        ],
        AttributeDefinitions=[
            {"AttributeName": KIND, "AttributeType": "S"},
            {"AttributeName": ID, "AttributeType": "S"},
        ],
        BillingMode="PAY_PER_REQUEST",
    )
    table.wait_until_exists()
    return table


def open_store(env: Mapping[str, str] = os.environ) -> Store | SqlStore:
    backend = env.get("STORE_BACKEND", "").strip().lower()
    if backend == "postgres":
        url = env.get("DATABASE_URL", "").strip()
        if not url:
            raise ValueError("Missing settings: DATABASE_URL")
        return SqlStore(url, postgres=True)
    if backend == "sqlite" or (not backend and not env.get("AWS_REGION")):
        return SqlStore(env.get("SQLITE_PATH", "data/jobs-agent.sqlite"))
    if backend not in ("", "dynamodb"):
        raise ValueError(f"Unknown STORE_BACKEND: {backend}")
    values = {name: env.get(name, "").strip() for name in ("JOBS_TABLE", "AWS_REGION")}
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise ValueError(f"Missing settings: {', '.join(missing)}")
    resource = boto3.resource("dynamodb", region_name=values["AWS_REGION"])
    return Store(resource.Table(values["JOBS_TABLE"]))
