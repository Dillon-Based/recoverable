#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

# If the recorder cannot start, the operator can still destroy the estate.
# The launch marker keeps a nonzero estate outcome from causing a second run.
if [[ -n "${RECOVERABLE_LIVE_RESULTS:-}" && -z "${RECOVERABLE_DEMO_EVIDENCE_DIR:-}" &&
      ( "${1:-}" == demo || "${1:-}" == down ) ]]; then
  if launch_marker=$(mktemp); then
    capture_status=0
    uv run python -m scripts.demo_evidence "$1" --live-results="$RECOVERABLE_LIVE_RESULTS" \
      --launch-marker="$launch_marker" || capture_status=$?
    if [[ -s "$launch_marker" ]]; then
      rm -f "$launch_marker"
      exit "$capture_status"
    fi
    rm -f "$launch_marker"
  fi
  echo "demo evidence recorder did not start; continuing without capture." >&2
fi

# service name == ECR repo suffix == Dockerfile SERVICE arg; Terraform output prefix uses underscores.
SERVICES=(api payments-svc ledger-svc card-network)
ECS_SERVICES=("${SERVICES[@]/#/recoverable-}")
CLUSTER=recoverable-demo

# Terraform gets refreshing credentials; the Python steps refresh from the login cache themselves.
# shellcheck source=scripts/aws-creds.sh
source scripts/aws-creds.sh

evidence_dir="${RECOVERABLE_DEMO_EVIDENCE_DIR:-}"

# Only retain the state identity. The full state contains the database password.
capture_estate_identity() {
  local state_identity deployments
  # A force-new-deployment can change the running workload without changing Terraform's serial.
  state_identity=$(terraform -chdir=infra/estate state pull 2>/dev/null |
    "$RECOVERABLE_DEMO_EVIDENCE_PYTHON" -c '
import json, sys
state = json.load(sys.stdin)
print(state["lineage"], state["serial"])
' 2>/dev/null) || return 0
  deployments=$(aws ecs describe-services --region us-east-1 --cluster "$CLUSTER" \
    --services "${ECS_SERVICES[@]}" \
    --query "services[].{name:serviceName,ids:deployments[?status=='PRIMARY'].id}" --output json 2>/dev/null) || return 0
  "$RECOVERABLE_DEMO_EVIDENCE_PYTHON" -c '
import json, sys
services = {row["name"]: row["ids"] for row in json.load(sys.stdin)}
if services.keys() != set(sys.argv[2:]) or any(len(ids) != 1 or not ids[0] for ids in services.values()):
    sys.exit(1)
print(sys.argv[1])
print(json.dumps(services, sort_keys=True))
' "$state_identity" "${ECS_SERVICES[@]}" <<<"$deployments" >"$evidence_dir/estate" 2>/dev/null || true
}

capture_trace_bucket() {
  local bucket object_count
  bucket=$(terraform -chdir=infra/estate output -raw trace_bucket_name 2>/dev/null) || return 0
  object_count=$(aws s3api list-objects-v2 --bucket "$bucket" --prefix traces/ --max-keys 1 \
    --query KeyCount --output text --region us-east-1 2>/dev/null) || return 0
  if [[ "$object_count" == 1 ]]; then
    printf '%s\n' "$bucket" >"$evidence_dir/trace-bucket" || true
  fi
}

if [[ -z "${RECOVERABLE_STATE_BUCKET:-}" ]]; then
  echo "Set RECOVERABLE_STATE_BUCKET to the manually applied bootstrap bucket; see docs/operator-guide.md." >&2
  exit 1
fi
if ! aws s3api head-bucket --bucket "$RECOVERABLE_STATE_BUCKET" --region us-east-1; then
  echo "Cannot access bootstrap bucket in us-east-1; apply bootstrap and configure AWS credentials first." >&2
  exit 1
fi
terraform -chdir=infra/estate init -reconfigure \
  -backend-config="bucket=$RECOVERABLE_STATE_BUCKET" \
  -backend-config="key=recoverable/estate.tfstate" \
  -backend-config="region=us-east-1" -input=false

up_estate() {
  targets=()
  for service in "${SERVICES[@]}"; do
    targets+=("-target=aws_ecr_repository.${service//-/_}")
  done
  terraform -chdir=infra/estate apply -input=false -auto-approve "${targets[@]}"
  logged_in=""
  for service in "${SERVICES[@]}"; do
    repository=$(terraform -chdir=infra/estate output -raw "${service//-/_}_repository_url")
    if [[ -z "$logged_in" ]]; then
      aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin "${repository%%/*}"
      logged_in=1
    fi
    docker build --platform linux/amd64 --build-arg "SERVICE=$service" -t "$repository:latest" sample-app
    docker push "$repository:latest"
  done
  # Deploy and stabilize the versioned ledger before payments begins using it.
  terraform -chdir=infra/estate apply -input=false -auto-approve -target=aws_ecs_service.ledger_svc
  aws ecs update-service --region us-east-1 --cluster "$CLUSTER" --service recoverable-ledger-svc --force-new-deployment >/dev/null
  aws ecs wait services-stable --region us-east-1 --cluster "$CLUSTER" --services recoverable-ledger-svc
  terraform -chdir=infra/estate apply -input=false -auto-approve
  for service in "${ECS_SERVICES[@]}"; do
    aws ecs update-service --region us-east-1 --cluster "$CLUSTER" --service "$service" --force-new-deployment >/dev/null
  done
  aws ecs wait services-stable --region us-east-1 --cluster "$CLUSTER" --services "${ECS_SERVICES[@]}"
  terraform -chdir=infra/estate output -raw alb_url
  echo
}

# `make demo`: the whole loop. Stops at the first failing step, leaves the estate up, and commits
# nothing; `down` stays separate. Runs no git command of its own and never writes git state:
# discover.sh and experiment.sh fetch origin/main for the ledger guard, which reads git.
LEDGER=evidence/ledger
step=""

# Under `set -e` any failing command ends the run; this names the step it was in.
report_failed_step() {
  local status=$?
  if ((status)) && [[ -n "$step" ]]; then
    echo "demo: step failed: $step" >&2
  fi
}

fail_check() {
  step="check: $1"
  exit 1
}

# Normal Experiments only: the top-level experiments.yaml entries with no `component:` key
# (an entry with one is a variant, such as the forced-abort run).
target_components() {
  awk '
    /^[A-Za-z0-9][A-Za-z0-9_-]*:/ { if (name != "" && !variant) print name; name = $1; sub(/:$/, "", name); variant = 0; next }
    /^[[:space:]]+component:/ { variant = 1 }
    END { if (name != "" && !variant) print name }
  ' experiments.yaml
}

ledger_files() {
  find "$LEDGER" -name "*-$1-*.jsonl" 2>/dev/null | sort || true
}

run_demo() {
  local components component alb new_files count file
  work=$(mktemp -d)
  trap 'report_failed_step; rm -rf "$work"' EXIT
  # The fallback comparison runs the Policies after the Experiments: find a missing Conftest before deploying.
  step="find conftest"
  if ! command -v conftest >/dev/null; then
    echo "demo: conftest is not on PATH; see docs/operator-guide.md, \"Prerequisites\"." >&2
    exit 1
  fi
  step="read experiments.yaml"
  components=$(target_components)
  [[ -n "$components" ]]
  { ledger_files discovery; ledger_files experiment; } >"$work/before"
  : >"$work/started"
  echo "demo: target Components: $(tr '\n' ' ' <<<"$components")" >&2

  step="up"
  up_estate >&2
  alb=$(terraform -chdir=infra/estate output -raw alb_url)
  [[ -n "$alb" ]]
  if [[ -n "$evidence_dir" ]]; then
    touch "$evidence_dir/deployed" || true
    capture_estate_identity
  fi
  step="probe"
  if [[ -n "$evidence_dir" ]]; then
    uv run recoverable probe --catalog "$alb" --duration 60 | tee "$evidence_dir/probes" || {
      probe_status=${PIPESTATUS[0]}
      if ((probe_status)); then
        exit "$probe_status"
      fi
    }
  else
    uv run recoverable probe --catalog "$alb" --duration 60
  fi
  step="discover"
  ./scripts/discover.sh
  if [[ -n "$evidence_dir" ]]; then
    touch "$evidence_dir/discovered" || true
  fi
  step="runbooks"
  uv run recoverable runbooks
  for component in $components; do
    step="experiment $component"
    COMPONENT="$component" ./scripts/experiment.sh
  done
  step="fallback comparison"
  # Pinned to what-if/as_of, so this run's new records do not move it; a changed cost model or Policy does.
  uv run recoverable forecast --what-if
  step="report"
  # The dashboard at site/ and the report at site/report/, both from one site-data.json; as_of is now
  # because the new records are newer than HEAD. `date` drops the fraction of a second, so wait one first: a record written
  # in the current second would otherwise be later than `as_of` and missing from the report.
  sleep 1
  ./scripts/build-pages.sh --as-of "$(date -u +%Y-%m-%dT%H:%M:%SZ)"

  # What the run must have left: new records, regenerated Runbooks, a built report and dashboard.
  step="check"
  new_files=$({ ledger_files discovery; ledger_files experiment; } | grep -vxFf "$work/before" || true)
  if [[ $(grep -c -- '-discovery-' <<<"$new_files" || true) -ne 1 ]]; then
    fail_check "expected exactly one new Discovery Record in $LEDGER"
  fi
  for component in $components; do
    count=0
    while IFS= read -r file; do
      if [[ "$file" == *-experiment-* ]] && grep -qF "\"target_component\": \"$component\"" "$file"; then
        count=$((count + 1))
      fi
    done <<<"$new_files"
    ((count == 1)) || fail_check "expected exactly one new Experiment Record for $component in $LEDGER, found $count"
  done
  [[ -n $(find runbooks -name '*.md' -newer "$work/started" 2>/dev/null) ]] || fail_check "no Runbook was regenerated in runbooks/"
  [[ -n $(find site/report -maxdepth 1 -name index.html -newer "$work/started" 2>/dev/null) ]] || fail_check "report site/report/index.html was not built"
  [[ -n $(find site -maxdepth 1 -name index.html -newer "$work/started" 2>/dev/null) ]] || fail_check "dashboard site/index.html was not built"

  step=""
  echo
  echo "demo: done. The estate is still up; run 'make demo-down' when finished."
  echo "demo: nothing was committed. Check, then commit and push:"
  echo "  uv run recoverable ledger-guard --base origin/main"
  echo "  git add $LEDGER runbooks state what-if"
  echo "  git commit -m 'demo run'   # on a branch; push it for a pull request"
}

case "${1:-}" in
  up)
    up_estate
    ;;
  down)
    if [[ -n "$evidence_dir" ]]; then
      capture_estate_identity
      terraform -chdir=infra/estate state list >"$evidence_dir/state-before" 2>/dev/null ||
        { : >"$evidence_dir/state-before" || true; }
      capture_trace_bucket
    fi
    destroy_status=0
    terraform -chdir=infra/estate destroy -input=false -auto-approve || destroy_status=$?
    # Runs whatever destroy returned: a failed destroy is when leftovers are likely.
    check_status=0
    uv run python scripts/teardown_check.py || check_status=$?
    if ((destroy_status)); then
      echo "terraform destroy failed (exit $destroy_status)." >&2
      exit "$destroy_status"
    fi
    if [[ -n "$evidence_dir" && "$check_status" == 0 ]]; then
      if aws s3api head-bucket --bucket "$RECOVERABLE_STATE_BUCKET" --region us-east-1; then
        touch "$evidence_dir/bootstrap-ok" || true
      fi
      if [[ -s "$evidence_dir/trace-bucket" ]]; then
        # A failing HeadBucket is ambiguous. Check absence via a successful owned-bucket list.
        if buckets=$(aws s3api list-buckets --query 'Buckets[].Name' --output json --region us-east-1 2>/dev/null); then
          if "$RECOVERABLE_DEMO_EVIDENCE_PYTHON" -c '
import json, sys
names = json.load(sys.stdin)
sys.exit(not isinstance(names, list) or sys.argv[1] in names)
' "$(cat "$evidence_dir/trace-bucket")" <<<"$buckets"; then
            touch "$evidence_dir/trace-bucket-removed" || true
          fi
        fi
      fi
    fi
    exit "$check_status"
    ;;
  demo) run_demo ;;
  *) echo "Usage: $0 up|down|demo" >&2; exit 2 ;;
esac
