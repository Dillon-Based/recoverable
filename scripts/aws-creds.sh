# shellcheck shell=bash
# Sourced by demo.sh and discover.sh: AWS credentials for a run that outlasts 15 minutes.
#
# `aws login` keys last 15 minutes; the CLI and boto3 refresh them from the login cache for up
# to 12 hours, but the pinned AWS provider cannot read that cache. With the
# `recoverable-terraform` profile (credential_process = aws configure export-credentials
# --profile default; see docs/operator-guide.md), the provider refreshes its own keys mid-apply, so even the
# first Multi-AZ RDS wait never outlives them. Without it, each Terraform call gets a fresh
# export, which a single call longer than the cached keys' remaining life can still outlive.

TF_PROFILE="${RECOVERABLE_TF_PROFILE:-recoverable-terraform}"

# `aws configure export-credentials --format env` leaves AWS_CREDENTIAL_EXPIRATION behind.
# Exported keys override `aws login` for every tool, cannot refresh, and expire mid-run.
if [[ -n "${AWS_CREDENTIAL_EXPIRATION:-}" ]]; then
  echo "Exported aws login keys found (AWS_CREDENTIAL_EXPIRATION=$AWS_CREDENTIAL_EXPIRATION)." >&2
  echo "They expire 15 minutes after export and override aws login. Clear them and rerun:" >&2
  echo "  unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_CREDENTIAL_EXPIRATION" >&2
  exit 1
fi

terraform() (
  if aws configure get credential_process --profile "$TF_PROFILE" >/dev/null 2>&1; then
    unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
    export AWS_PROFILE="$TF_PROFILE"
  else
    eval "$(aws configure export-credentials --format env)"
  fi
  command terraform "$@"
)
