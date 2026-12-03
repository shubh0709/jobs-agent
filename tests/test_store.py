import boto3
import pytest
from moto import mock_aws

from agent.store import Store, create_table


@pytest.fixture
def store(monkeypatch):
    # moto fakes DynamoDB in memory: no real table, no real credentials, no network.
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        resource = boto3.resource("dynamodb", region_name="ap-south-1")
        yield Store(create_table(resource, "jobs-test"))


























