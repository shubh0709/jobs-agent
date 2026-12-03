import pytest

ENV = {
    "MODEL_PROVIDER": "bedrock",
    "BEDROCK_MODEL_ID": "example.model-v1:0",
    "AWS_REGION": "ap-south-1",
}


@pytest.fixture(autouse=True)
def fake_aws_credentials(monkeypatch):
    # Building the client must never depend on, or touch, real credentials.
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.delenv("AWS_PROFILE", raising=False)




















