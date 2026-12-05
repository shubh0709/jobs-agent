"""Create the DynamoDB table named by JOBS_TABLE (on-demand billing). Safe to re-run.

uv run python scripts/create_table.py
"""

import sys
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.settings import load_settings
from agent.store import create_table


def main() -> None:
    env = load_settings()
    name, region = env.get("JOBS_TABLE"), env.get("AWS_REGION")
    if not name or not region:
        sys.exit("Set JOBS_TABLE and AWS_REGION (see .env.example)")
    resource = boto3.resource("dynamodb", region_name=region)
    account = boto3.client("sts", region_name=region).get_caller_identity()["Account"]
    if name in [table.name for table in resource.tables.all()]:
        print(f"Table {name} already exists in account {account} ({region}).")
        return
    create_table(resource, name)
    print(f"Created table {name} in account {account} ({region}).")


if __name__ == "__main__":
    main()
