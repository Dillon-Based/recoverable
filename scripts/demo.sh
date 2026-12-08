#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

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
    terraform -chdir=infra/estate apply -input=false -auto-approve -target=aws_ecr_repository.api
    repository=$(terraform -chdir=infra/estate output -raw repository_url)
    registry=${repository%%/*}
    aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin "$registry"
    docker build --platform linux/amd64 -t "$repository:latest" sample-app
    docker push "$repository:latest"
    terraform -chdir=infra/estate apply -input=false -auto-approve
    aws ecs update-service --region us-east-1 --cluster recoverable-demo --service recoverable-api --force-new-deployment >/dev/null
    aws ecs wait services-stable --region us-east-1 --cluster recoverable-demo --services recoverable-api
    terraform -chdir=infra/estate output -raw alb_url
    echo
    ;;
  down)
    terraform -chdir=infra/estate destroy -input=false -auto-approve
    ;;
  *) echo "Usage: $0 up|down" >&2; exit 2 ;;
esac
