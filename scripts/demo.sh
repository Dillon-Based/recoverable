#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

# service name == ECR repo suffix == Dockerfile SERVICE arg; Terraform output prefix uses underscores.
SERVICES=(api payments-svc ledger-svc card-network)
CLUSTER=recoverable-demo

# `aws login` credentials last 15 minutes and only the CLI and SDKs refresh them; the pinned AWS
# provider cannot read them. Each Terraform call gets a fresh export in a subshell, so the Python
# steps keep refreshing from the login cache instead of inheriting a snapshot that expires mid-run.
terraform() (
  eval "$(aws configure export-credentials --format env)"
  command terraform "$@"
)

if [[ -z "${RECOVERABLE_STATE_BUCKET:-}" ]]; then
  echo "Set RECOVERABLE_STATE_BUCKET to the manually applied bootstrap bucket; see README.md." >&2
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
  ecs_services=()
  for service in "${SERVICES[@]}"; do
    ecs_services+=("recoverable-$service")
    aws ecs update-service --region us-east-1 --cluster "$CLUSTER" --service "recoverable-$service" --force-new-deployment >/dev/null
  done
  aws ecs wait services-stable --region us-east-1 --cluster "$CLUSTER" --services "${ecs_services[@]}"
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
  step="probe"
  uv run recoverable probe --catalog "$alb" --duration 60
  step="discover"
  ./scripts/discover.sh
  step="runbooks"
  uv run recoverable runbooks
  for component in $components; do
    step="experiment $component"
    COMPONENT="$component" ./scripts/experiment.sh
  done
  step="report"
  # The dashboard at site/ and the report at site/report/, both from one site-data.json; as_of is now
  # because the new records are newer than HEAD.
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
  echo "  git add $LEDGER runbooks state"
  echo "  git commit -m 'demo run'   # on a branch; push it for a pull request"
}

case "${1:-}" in
  up)
    up_estate
    ;;
  down)
    destroy_status=0
    terraform -chdir=infra/estate destroy -input=false -auto-approve || destroy_status=$?
    # Runs whatever destroy returned: a failed destroy is when leftovers are likely.
    check_status=0
    uv run python scripts/teardown_check.py || check_status=$?
    if ((destroy_status)); then
      echo "terraform destroy failed (exit $destroy_status)." >&2
      exit "$destroy_status"
    fi
    exit "$check_status"
    ;;
  demo) run_demo ;;
  *) echo "Usage: $0 up|down|demo" >&2; exit 2 ;;
esac
