"""One place that builds the Bedrock chat client, shared by every pipeline.

AWS credentials are not settings here: they come from the standard AWS chain (a named profile on
the laptop, the execution role on Lambda), so no key is ever stored in this project.

Retries are raised above the default: extracting from many emails in parallel bursts past the
model's request-rate limit, and the client should then wait and try again instead of failing the
run. The read timeout stops a stuck connection from holding the whole job.

No temperature is set: current Claude models reject non-default sampling settings. The reply cap
leaves room for the model's own reasoning, which counts towards it.
"""

import os
from collections.abc import Mapping

from botocore.config import Config
from langchain_aws import ChatBedrockConverse

REQUIRED = ["BEDROCK_MODEL_ID", "AWS_REGION"]
MAX_ATTEMPTS = 8
REQUEST_TIMEOUT_SECONDS = 120
MAX_OUTPUT_TOKENS = 8000


def build_llm(env: Mapping[str, str] = os.environ) -> ChatBedrockConverse:
    # Values are stripped: a stray newline in a setting is a classic cause of confusing failures.
    values = {name: env.get(name, "").strip() for name in REQUIRED}
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise ValueError(f"Missing settings: {', '.join(missing)}")
    return ChatBedrockConverse(
        model=values["BEDROCK_MODEL_ID"],
        region_name=values["AWS_REGION"],
        max_tokens=MAX_OUTPUT_TOKENS,
        config=Config(
            retries={"total_max_attempts": MAX_ATTEMPTS, "mode": "adaptive"},
            read_timeout=REQUEST_TIMEOUT_SECONDS,
        ),
    )
