#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

# service name == ECR repo suffix == Dockerfile SERVICE arg; Terraform output prefix uses underscores.
SERVICES=(api payments-svc ledger-svc card-network)
CLUSTER=recoverable-demo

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

case "${1:-}" in
  up)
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
  *) echo "Usage: $0 up|down" >&2; exit 2 ;;
esac
