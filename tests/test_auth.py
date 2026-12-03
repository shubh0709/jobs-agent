import json

from agent.auth import (
    DOCUMENT_SCOPES,
    credentials_from_env,
)

TOKEN = {
    "client_id": "client-id-123",
    "client_secret": "client-secret-456",
    "refresh_token": "refresh-token-789",
    "token_uri": "https://oauth2.googleapis.com/token",
}


def env(**overrides):
    return {"GOOGLE_TOKEN_JSON": json.dumps(TOKEN), **overrides}




def test_local_document_connection_uses_only_document_scopes():
    creds = credentials_from_env(env(), DOCUMENT_SCOPES)
    assert sorted(creds.scopes) == sorted(DOCUMENT_SCOPES)
    assert all("gmail" not in scope and "spreadsheets" not in scope for scope in creds.scopes)












