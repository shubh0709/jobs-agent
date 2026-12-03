"""Build the chat client shared by mail extraction and resume suggestions.

OpenAI is the default provider. The key comes from the environment or a gitignored local .env.
The original AWS Bedrock provider remains available when MODEL_PROVIDER=bedrock.

Retries are raised above the default: extracting from many emails in parallel bursts past the
model's request-rate limit, and the client should then wait and try again instead of failing the
run. The read timeout stops a stuck connection from holding the whole job.

No temperature is set, to keep both providers' sampling defaults. The reply cap leaves room
for a model's own reasoning, which counts towards it.
"""

import os
from collections.abc import Mapping

from botocore.config import Config
from langchain_aws import ChatBedrockConverse
from langchain_openai import ChatOpenAI

REQUIRED = ["OPENAI_API_KEY"]
MAX_ATTEMPTS = 8
REQUEST_TIMEOUT_SECONDS = 120
MAX_OUTPUT_TOKENS = 8000


def build_llm(env: Mapping[str, str] = os.environ) -> ChatOpenAI | ChatBedrockConverse:
    if env.get("MODEL_PROVIDER", "openai").strip().lower() == "bedrock":
        values = {
            name: env.get(name, "").strip()
            for name in ("BEDROCK_MODEL_ID", "AWS_REGION")
        }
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
    # Values are stripped: a stray newline in a setting is a classic cause of confusing failures.
    values = {name: env.get(name, "").strip() for name in REQUIRED}
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise ValueError(f"Missing settings: {', '.join(missing)}")
    return ChatOpenAI(
        model=env.get("OPENAI_MODEL", "gpt-4.1-mini").strip() or "gpt-4.1-mini",
        api_key=values["OPENAI_API_KEY"],
        max_tokens=MAX_OUTPUT_TOKENS,
        max_retries=MAX_ATTEMPTS,
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
