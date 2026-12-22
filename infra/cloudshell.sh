#!/usr/bin/env bash
# Run in the staging operator's authenticated AWS CloudShell, from the checked-out release.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $# -ne 2 || ! "$1" =~ ^[0-9]{12}$ ]]; then
  echo "Usage: bash infra/cloudshell.sh EXPECTED_ACCOUNT OPERATOR_EMAIL" >&2
  exit 2
fi
region=us-east-1
actual=$(aws sts get-caller-identity --query Account --output text --region "$region")
if [[ "$actual" != "$1" ]]; then
  echo "AWS account mismatch. Select the personal Replywise console session." >&2
  exit 1
fi
if [[ ! -f artifacts/replywise.zip ]]; then
  echo "Upload the tested replywise.zip with CloudShell Actions > Upload file." >&2
  echo "Then copy it from your CloudShell home into artifacts/replywise.zip in this checkout." >&2
  exit 1
fi
python3 infra/deploy.py plan --account "$1" --region "$region" --alerts "$2"
