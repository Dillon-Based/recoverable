#!/usr/bin/env bash
# `make discover`: one Discovery run against the deployed estate. Writes state/ and one
# Discovery Record, then runs the ledger guard (AD-13). Never commits or pushes. Run it
# from the checkout that deployed the estate, since Declared Dependencies come from its code.
set -euo pipefail
cd "$(dirname "$0")/.."

# `aws login` credentials last 15 minutes and only the CLI and SDKs refresh them; the pinned AWS
# provider cannot read them. Each Terraform call gets a fresh export in a subshell (see demo.sh).
terraform() (
  eval "$(aws configure export-credentials --format env)"
  command terraform "$@"
)

if [[ -z "${RECOVERABLE_STATE_BUCKET:-}" ]]; then
  echo "Set RECOVERABLE_STATE_BUCKET to the manually applied bootstrap bucket; see README.md." >&2
  exit 1
fi

# Checked before the run too: a base the guard cannot use would leave a record behind.
git fetch origin main
uv run recoverable ledger-guard --base origin/main

terraform -chdir=infra/estate init -reconfigure \
  -backend-config="bucket=$RECOVERABLE_STATE_BUCKET" \
  -backend-config="key=recoverable/estate.tfstate" \
  -backend-config="region=us-east-1" -input=false

# The plan and the state hold the database password, so they never outlive this run.
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

terraform -chdir=infra/estate plan -lock=false -refresh=false -input=false -out="$work/plan.tfplan"
terraform -chdir=infra/estate show -json "$work/plan.tfplan" > "$work/plan.json"
terraform -chdir=infra/estate show -json > "$work/state.json"
bucket=$(terraform -chdir=infra/estate output -raw trace_bucket_name)

uv run recoverable discover --plan "$work/plan.json" --state "$work/state.json" --traces "s3://$bucket/traces/"
uv run recoverable ledger-guard --base origin/main
