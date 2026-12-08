#!/usr/bin/env bash
# Capture tests/fixtures/estate/plan.json: a real `terraform show -json` plan of
# infra/estate against an empty local state. It reads AWS (data sources), changes
# nothing there and never opens the shared S3 state. The AWS provider cannot read
# `aws login` credentials; export them first (see AGENTS.md).
set -euo pipefail
cd "$(dirname "$0")/.."

# Either one would point Terraform back at another backend or workspace.
unset TF_DATA_DIR TF_WORKSPACE

work=$(mktemp -d)
# The raw plan names the caller and the account, so it never outlives this run.
trap 'rm -rf "$work"' EXIT

# Only the sources: infra/estate/.terraform remembers the S3 backend.
cp infra/estate/*.tf infra/estate/*.sh infra/estate/.terraform.lock.hcl "$work"/
cat > "$work/backend_override.tf" <<'HCL'
terraform {
  backend "local" {}
}
HCL

terraform -chdir="$work" init -input=false -lockfile=readonly
terraform -chdir="$work" plan -refresh=false -input=false -out=plan.tfplan
terraform -chdir="$work" show -json plan.tfplan > "$work/plan.raw.json"
uv run python scripts/scrub-plan-fixture.py "$work/plan.raw.json" tests/fixtures/estate/plan.json
echo "tests/fixtures/estate/plan.json: written; inspect it, then run uv run pytest"
