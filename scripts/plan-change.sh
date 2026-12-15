#!/usr/bin/env bash
# BASE HEAD OUT are disposable checkouts and an output directory.
set -euo pipefail
base=$1 head=$2
mkdir -p "$3" "$TF_PLUGIN_CACHE_DIR"
out=$(cd "$3" && pwd)
scratch=$(mktemp -d "$out/terraform.XXXXXXXX")

# init -backend=false alone leaves the S3 backend uninitialised and plan refuses
# to run. Override it before init. Only one init may populate the cache at once.
for side in base head; do
  dir="${!side}/infra/estate"
  printf 'terraform {\n  backend "local" {\n    path = "%s/%s.tfstate"\n  }\n}\n' \
    "$scratch" "$side" > "$dir/backend_override.tf"
  TF_DATA_DIR="$scratch/$side" terraform -chdir="$dir" init -input=false
done

plan() {
  local side=$1
  local dir="${!side}/infra/estate"
  export TF_DATA_DIR="$scratch/$side"
  terraform -chdir="$dir" plan -lock=false -refresh=false -input=false -out="$scratch/$side.tfplan"
  terraform -chdir="$dir" show -json "$scratch/$side.tfplan" > "$out/$side.json"
}

plan base & base_pid=$!
plan head & head_pid=$!
status=0
wait "$base_pid" || status=1
wait "$head_pid" || status=1
exit "$status"
