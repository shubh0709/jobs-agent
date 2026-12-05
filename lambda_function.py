"""AWS Lambda entry point.

Two ways in:
- The schedule (or a direct invoke) runs the daily job.
- The function's own web link, opened with the right token, starts a run in the background and
  answers at once. Without the token it does nothing.

Secrets are read from SSM Parameter Store at start, never stored in the function's settings.
"""

import hmac
import json
import os

import boto3

PARAMETERS = {  # parameter name under the prefix -> setting it fills
    "google-token-json": "GOOGLE_TOKEN_JSON",
    "profile-toml": "PROFILE_TOML",
    "run-token": "RUN_TOKEN",
}


def load_parameters(env=os.environ, ssm=None) -> None:
    prefix = env["PARAM_PREFIX"].rstrip("/")
    ssm = ssm or boto3.client("ssm")
    names = [f"{prefix}/{name}" for name in PARAMETERS]
    found = ssm.get_parameters(Names=names, WithDecryption=True)
    for parameter in found["Parameters"]:
        env[PARAMETERS[parameter["Name"].rsplit("/", 1)[-1]]] = parameter["Value"]


def is_web_request(event: dict) -> bool:
    return "requestContext" in event and "http" in event.get("requestContext", {})


def token_ok(event: dict, expected: str) -> bool:
    given = (event.get("queryStringParameters") or {}).get("token", "")
    return bool(expected) and hmac.compare_digest(given.encode(), expected.encode())


def handler(
    event,
    context,
    env=os.environ,
    lambda_client=None,
    run=None,
    draft=None,
    tailor=None,
    roles=None,
):
    load_parameters(env)
    if is_web_request(event):
        if not token_ok(event, env.get("RUN_TOKEN", "")):
            return {"statusCode": 403, "body": "Forbidden"}
        client = lambda_client or boto3.client("lambda")
        client.invoke(
            FunctionName=context.invoked_function_arn,
            InvocationType="Event",
            Payload=json.dumps({"source": "link"}).encode(),
        )
        return {
            "statusCode": 202,
            "body": "Started. The Today tab will be updated in about two minutes.",
        }
    if event.get("task") == "roles":
        from agent.runtime import run_roles

        summary = (roles or run_roles)(env)
        print(json.dumps(summary))
        return summary
    if event.get("task") == "tailor":
        from agent.runtime import suggest_tweaks

        make = tailor or suggest_tweaks
        return make(env, str(event.get("id", "")), str(event.get("description", "")))
    if event.get("task") == "draft":
        from agent.runtime import create_draft

        return (draft or create_draft)(env, str(event.get("key", "")))
    if run is None:
        from agent.runtime import run
    summary = run(env)
    print(json.dumps(summary))
    return summary
