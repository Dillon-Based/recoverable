#!/usr/bin/env bash
# Capture only: plans use isolated local state; deployed state and S3 are read-only.
set -euo pipefail
cd "$(dirname "$0")/.."
unset TF_DATA_DIR TF_WORKSPACE
umask 077
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/estate" "$work/untagged"
cp infra/estate/*.tf infra/estate/*.sh infra/estate/.terraform.lock.hcl "$work/estate/"
cp tests/fixture_sources/untagged/*.tf tests/fixture_sources/untagged/.terraform.lock.hcl "$work/untagged/"
cat > "$work/estate/backend_override.tf" <<'HCL'
terraform {
  backend "local" {}
}
HCL
for module in estate untagged; do
  terraform -chdir="$work/$module" init -input=false -lockfile=readonly
  terraform -chdir="$work/$module" plan -refresh=false -input=false -out=plan.tfplan
  terraform -chdir="$work/$module" show -json plan.tfplan > "$work/$module.json"
done
terraform -chdir=infra/estate state pull > "$work/state.json"
bucket=$(terraform -chdir=infra/estate output -raw trace_bucket_name)
aws s3api list-objects-v2 --bucket "$bucket" --prefix traces/ --output json > "$work/objects.json"
uv run python scripts/capture-fixtures.py select-trace "$work/objects.json" > "$work/key"
aws s3api get-object --bucket "$bucket" --key "$(cat "$work/key")" "$work/trace.json" > /dev/null
uv run python scripts/capture-fixtures.py publish "$work" "${RECOVERABLE_FIXTURES_DIR:-tests/fixtures}"
