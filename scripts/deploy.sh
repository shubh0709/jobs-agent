#!/usr/bin/env bash
# Build and deploy the daily run to AWS. Creates or updates one CloudFormation stack.
#   scripts/deploy.sh you@example.com                        # 7 am India time, daily
#   scripts/deploy.sh you@example.com "cron(0 7,19 * * ? *)"  # 7 am and 7 pm
# Reads non-secret settings from .env. Secrets go to Parameter Store with scripts/push_params.sh.
set -euo pipefail
cd "$(dirname "$0")/.."
ALARM_EMAIL="${1:?usage: scripts/deploy.sh <alarm email> [schedule]}"
SCHEDULE="${2:-cron(0 7 * * ? *)}"
setting() { grep -E "^$1=" .env | tail -1 | cut -d= -f2-; }
export AWS_PROFILE="$(setting AWS_PROFILE)" AWS_REGION="$(setting AWS_REGION)"
ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
BUCKET="jobs-agent-deploy-${ACCOUNT}-${AWS_REGION}"

echo "Building the package for Lambda (Linux, arm64, Python 3.12)..."
rm -rf build && mkdir -p build/package
uv export --no-dev --no-hashes --no-emit-project -o build/requirements.txt -q
# boto3 is already in the Lambda runtime; leaving it out keeps the package small.
grep -v -E "^(boto3|botocore|s3transfer)==" build/requirements.txt > build/requirements.lambda.txt
uv pip install -q -r build/requirements.lambda.txt --target build/package \
  --python-platform aarch64-manylinux_2_28 --python-version 3.12 --only-binary=:all:
cp -r agent lambda_function.py templates.toml companies.toml build/package/
find build/package -name "__pycache__" -type d -prune -exec rm -rf {} +
echo "Package size: $(du -sh build/package | cut -f1)"
# The dashboard needs only the store module and its page; boto3 comes with the runtime.
mkdir -p build/dashboard/agent
cp dashboard_function.py dashboard.html templates.toml build/dashboard/
cp agent/__init__.py agent/store.py agent/calls.py agent/marks.py agent/asks.py agent/company_import.py agent/company_keys.py agent/latex_reference.py agent/resume_files.py agent/resume_versions.py build/dashboard/agent/
uv pip install -q 'pypdf>=5.0.0' --target build/dashboard \
  --python-platform aarch64-manylinux_2_28 --python-version 3.12 --only-binary=:all:

aws s3api head-bucket --bucket "$BUCKET" 2>/dev/null || {
  echo "Creating deployment bucket $BUCKET"
  aws s3api create-bucket --bucket "$BUCKET" \
    --create-bucket-configuration LocationConstraint="$AWS_REGION" >/dev/null
  aws s3api put-public-access-block --bucket "$BUCKET" --public-access-block-configuration \
    BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
}
aws cloudformation package --template-file infra/template.yaml --s3-bucket "$BUCKET" \
  --output-template-file build/packaged.yaml >/dev/null 2>&1
aws cloudformation deploy --template-file build/packaged.yaml --stack-name jobs-agent \
  --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset --parameter-overrides \
  "Schedule=$SCHEDULE" "AlarmEmail=$ALARM_EMAIL" "SheetId=$(setting SHEET_ID)" \
  "OwnerName=$(setting OWNER_NAME)" "ModelId=$(setting BEDROCK_MODEL_ID)" \
  "TableName=$(setting JOBS_TABLE)"
echo "Dashboard:"
aws cloudformation describe-stacks --stack-name jobs-agent \
  --query "Stacks[0].Outputs[?OutputKey=='DashboardAddress'].OutputValue" --output text
echo "Run link (add ?token=<run token>):"
aws cloudformation describe-stacks --stack-name jobs-agent \
  --query "Stacks[0].Outputs[?OutputKey=='RunLink'].OutputValue" --output text
