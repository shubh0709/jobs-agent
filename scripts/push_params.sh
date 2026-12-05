#!/usr/bin/env bash
# Copy this project's secrets to SSM Parameter Store (encrypted). YOU run it: it reads
# token.json and profile.toml. It never prints their contents.
#   scripts/push_params.sh            # token, profile, and a run token if none exists yet
#   scripts/push_params.sh --new-run-token
set -euo pipefail
cd "$(dirname "$0")/.."
setting() { grep -E "^$1=" .env | tail -1 | cut -d= -f2-; }
export AWS_PROFILE="$(setting AWS_PROFILE)" AWS_REGION="$(setting AWS_REGION)"
PREFIX="/jobs-agent"
[ -f token.json ] || { echo "token.json not found: run scripts/sign_in.py first."; exit 1; }
[ -f profile.toml ] || { echo "profile.toml not found: copy profile.example.toml first."; exit 1; }
put() { aws ssm put-parameter --name "$PREFIX/$1" --type SecureString --overwrite \
          --value "file://$2" --query Version --output text; }
echo "google-token-json -> version $(put google-token-json token.json)"
echo "profile-toml      -> version $(put profile-toml profile.toml)"
if [ "${1:-}" = "--new-run-token" ] || ! aws ssm get-parameter --name "$PREFIX/run-token" >/dev/null 2>&1; then
  TOKEN="$(openssl rand -hex 24)"
  aws ssm put-parameter --name "$PREFIX/run-token" --type SecureString --overwrite \
    --value "$TOKEN" >/dev/null
  echo "run-token         -> new. Your run link ends with: ?token=$TOKEN"
else
  echo "run-token         -> kept (use --new-run-token to replace it)"
fi
if [ "${1:-}" = "--new-dashboard-password" ] || ! aws ssm get-parameter --name "$PREFIX/dashboard-login" >/dev/null 2>&1; then
  PASSWORD="$(openssl rand -base64 18 | tr -d '/+=')"
  aws ssm put-parameter --name "$PREFIX/dashboard-login" --type SecureString --overwrite \
    --value "owner:$PASSWORD" >/dev/null
  aws ssm put-parameter --name "$PREFIX/dashboard-secret" --type SecureString --overwrite \
    --value "$(openssl rand -hex 32)" >/dev/null
  echo "dashboard-login   -> new. Username: owner   Password: $PASSWORD"
else
  echo "dashboard-login   -> kept (use --new-dashboard-password to replace it)"
fi
