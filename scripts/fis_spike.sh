#!/usr/bin/env bash
# Operator only: blackhole payments-svc -> redis with AWS FIS while probing
# payments, then judge the run. Needs a deployed estate (`make demo-up` from
# this checkout) and exported AWS credentials (see AGENTS.md).
set -euo pipefail
cd "$(dirname "$0")/.."

export AWS_PAGER=""
REGION=us-east-1
CLUSTER=recoverable-demo
SERVICE=recoverable-payments-svc
READY_TIMEOUT=${FIS_SPIKE_READY_TIMEOUT:-300}
BASELINE_TIMEOUT=${FIS_SPIKE_BASELINE_TIMEOUT:-180}
BASELINE_RUN=30
EXPERIMENT_TIMEOUT=600
RECOVERY_SECONDS=60

payment_pid=""
control_pid=""
experiment_id=""
experiment_finished=""

die() {
  echo "$*" >&2
  exit 1
}

stop_probes() {
  local pid
  for pid in $payment_pid $control_pid; do
    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
  done
  payment_pid=""
  control_pid=""
}

cleanup() {
  local status=$?
  trap - EXIT
  trap '' INT TERM
  stop_probes
  if [[ -n "$experiment_id" && -z "$experiment_finished" ]]; then
    echo "Stopping unfinished experiment $experiment_id" >&2
    aws fis stop-experiment --region "$REGION" --id "$experiment_id" >/dev/null ||
      echo "Could not stop it; run: aws fis stop-experiment --region $REGION --id $experiment_id" >&2
  fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# --- Preflight -------------------------------------------------------------------

aws sts get-caller-identity --region "$REGION" >/dev/null ||
  die "No usable AWS credentials; see 'Credentials for Terraform' in AGENTS.md."
api=$(terraform -chdir=infra/estate output -raw api_url) ||
  die "Cannot read Terraform outputs; run 'make demo-up' from this checkout."
template_id=$(terraform -chdir=infra/estate output -raw fis_spike_template_id) ||
  die "No fis_spike_template_id output; run 'make demo-up' from this checkout."
[[ "$api" == http://* && "$template_id" == EXT* ]] ||
  die "Terraform outputs are empty; run 'make demo-up' from this checkout."
uv sync --locked --quiet

echo "Waiting for both $SERVICE tasks' SSM sidecars to be Online..."
deadline=$((SECONDS + READY_TIMEOUT))
instance_ids=""
while [[ -z "$instance_ids" ]]; do
  tasks=$(aws ecs list-tasks --region "$REGION" --cluster "$CLUSTER" --service-name "$SERVICE" \
    --desired-status RUNNING --query 'taskArns' --output text) || tasks=""
  ready_instances=""
  if [[ $(wc -w <<<"$tasks") -eq 2 ]]; then
    for task in $tasks; do
      task_status=$(aws ecs describe-tasks --region "$REGION" --cluster "$CLUSTER" --tasks "$task" \
        --query 'tasks[0].lastStatus' --output text) || task_status=""
      [[ "$task_status" == RUNNING ]] || break
      online=$(aws ssm describe-instance-information --region "$REGION" \
        --filters "Key=tag:ECS_TASK_ARN,Values=$task" \
        --query "InstanceInformationList[?PingStatus=='Online'].InstanceId" --output text) || online=""
      [[ "$online" == mi-* && $(wc -w <<<"$online") -eq 1 ]] || break
      ready_instances="$ready_instances $online"
    done
    if [[ $(wc -w <<<"$ready_instances") -eq 2 ]]; then
      instance_ids="$ready_instances"
    fi
  fi
  if [[ -z "$instance_ids" ]]; then
    ((SECONDS < deadline)) ||
      die "Not ready: no Online managed instance for each of the two RUNNING $SERVICE tasks; no experiment started."
    sleep 10
  fi
done
echo "Online:$instance_ids"

log_dir="test-results/fis-spike/$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$log_dir"

# --- Probes and baseline ----------------------------------------------------------

# One payment whose id the control probe reads back: that GET skips redis.
control_payment=$(curl --silent --show-error --fail --max-time 20 -X POST "$api/payments" \
  -H "Idempotency-Key: synthetic-control-$(uuidgen)" -H 'x-recoverable-synthetic: true' \
  -H 'Content-Type: application/json' \
  -d '{"from_account":"synthetic-payer","to_account":"synthetic-payee","amount_cents":1}') ||
  die "Not ready: could not post the control payment; no experiment started."
control_id=$(uv run python -c 'import json, sys; print(json.load(sys.stdin)["payment_id"])' <<<"$control_payment")

# Run the entry point directly so each PID is the probe itself.
.venv/bin/recoverable probe --payment "$api/payments" >"$log_dir/payment.log" 2>&1 &
payment_pid=$!
.venv/bin/recoverable probe "$api/payments/$control_id" >"$log_dir/control.log" 2>&1 &
control_pid=$!

steady() {
  [[ $(tail -n "$BASELINE_RUN" "$1" | grep -c '^SUCCESS ') -eq $BASELINE_RUN ]]
}

echo "Baseline: waiting for $BASELINE_RUN consecutive successes from both probes..."
deadline=$((SECONDS + BASELINE_TIMEOUT))
until steady "$log_dir/payment.log" && steady "$log_dir/control.log"; do
  ((SECONDS < deadline)) ||
    die "Not ready: no $BASELINE_RUN consecutive successes; no experiment started. Logs: $log_dir"
  sleep 2
done

# --- Experiment -------------------------------------------------------------------

started_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)
experiment_id=$(aws fis start-experiment --region "$REGION" --experiment-template-id "$template_id" \
  --query 'experiment.id' --output text)
echo "Experiment $experiment_id started; logs in $log_dir"

deadline=$((SECONDS + EXPERIMENT_TIMEOUT))
while [[ -z "$experiment_finished" ]]; do
  state=$(aws fis get-experiment --region "$REGION" --id "$experiment_id" \
    --query 'experiment.state.status' --output text) || state=unknown
  echo "  $(date -u +%H:%M:%SZ) experiment $state; last payment probe: $(tail -n 1 "$log_dir/payment.log" | cut -d' ' -f1)"
  case "$state" in
    completed | stopped | failed | cancelled) experiment_finished=1 ;;
    *)
      if ((SECONDS >= deadline)); then
        # Still judge it; experiment_finished stays empty, so the EXIT trap stops it.
        echo "Experiment $experiment_id still $state after ${EXPERIMENT_TIMEOUT}s; collecting evidence." >&2
        break
      fi
      sleep 10
      ;;
  esac
done

echo "Probing ${RECOVERY_SECONDS}s more..."
sleep "$RECOVERY_SECONDS"
stop_probes

# --- Evidence and verdict ----------------------------------------------------------

for instance_id in $instance_ids; do
  aws ssm list-command-invocations --region "$REGION" --instance-id "$instance_id" --details \
    --filters "key=InvokedAfter,value=$started_at" \
    --output json >"$log_dir/ssm-invocations-$instance_id.json" 2>&1 ||
    echo "Could not save SSM invocations for $instance_id" >&2
done
cat "$log_dir"/ssm-invocations-*.json >"$log_dir/ssm-invocations.json"
if ! aws fis get-experiment --region "$REGION" --id "$experiment_id" --output json >"$log_dir/experiment.json"; then
  rm -f "$log_dir/experiment.json"
  die "Could not save experiment $experiment_id. Once AWS calls work again, from $PWD run:
  aws fis get-experiment --region $REGION --id $experiment_id --output json >$log_dir/experiment.json
  uv run python scripts/fis_spike_verdict.py $log_dir"
fi

uv run python scripts/fis_spike_verdict.py "$log_dir"
