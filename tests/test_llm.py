import pytest

from agent.llm import (
    MAX_ATTEMPTS,
    MAX_OUTPUT_TOKENS,
    REQUEST_TIMEOUT_SECONDS,
    REQUIRED,
    build_llm,
)

ENV = {"BEDROCK_MODEL_ID": "example.model-v1:0", "AWS_REGION": "ap-south-1"}


@pytest.fixture(autouse=True)
def fake_aws_credentials(monkeypatch):
    # Building the client must never depend on, or touch, real credentials.
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.delenv("AWS_PROFILE", raising=False)


def test_the_client_uses_the_model_and_region_from_settings():
    llm = build_llm(ENV)
    assert llm.model_id == "example.model-v1:0"
    assert llm.region_name == "ap-south-1"


def test_required_settings_are_the_model_and_region():
    assert sorted(REQUIRED) == sorted(ENV)


def test_no_sampling_setting_is_sent_because_current_models_reject_them():
    llm = build_llm(ENV)
    assert llm.temperature is None
    assert llm.top_p is None


def test_replies_are_capped():
    assert build_llm(ENV).max_tokens == MAX_OUTPUT_TOKENS


def test_the_client_retries_rate_limits_and_times_out_stuck_calls():
    config = build_llm(ENV).client.meta.config
    assert config.retries["mode"] == "adaptive"
    assert config.retries["total_max_attempts"] == MAX_ATTEMPTS
    assert MAX_ATTEMPTS >= 6
    assert config.read_timeout == REQUEST_TIMEOUT_SECONDS
    assert 30 <= REQUEST_TIMEOUT_SECONDS <= 120


def test_missing_settings_are_named_in_the_error():
    with pytest.raises(ValueError, match="BEDROCK_MODEL_ID"):
        build_llm({"AWS_REGION": "ap-south-1"})


def test_a_whitespace_only_setting_counts_as_missing():
    with pytest.raises(ValueError, match="AWS_REGION"):
        build_llm({**ENV, "AWS_REGION": " \n"})


def test_stray_whitespace_in_a_setting_never_reaches_the_client():
    llm = build_llm({name: f"  {value}\n" for name, value in ENV.items()})
    assert llm.model_id == ENV["BEDROCK_MODEL_ID"]
    assert llm.region_name == ENV["AWS_REGION"]
