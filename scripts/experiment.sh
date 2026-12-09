#!/usr/bin/env bash
# `make experiment COMPONENT=x [VARIANT=y]`: one Experiment against the deployed estate. Writes one
# Experiment Record and the affected Runbooks, then runs the ledger guard (AD-13). Never commits or
# pushes. Operator only: needs AWS credentials (see AGENTS.md) and the estate up.
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ -z "${COMPONENT:-}" ]]; then
  echo "Set COMPONENT, for example: make experiment COMPONENT=card-network" >&2
  exit 1
fi

# Checked before the run too: a base the guard cannot use would leave a record behind.
git fetch origin main
uv run recoverable ledger-guard --base origin/main

args=("$COMPONENT")
if [[ -n "${VARIANT:-}" ]]; then
  args+=(--variant "$VARIANT")
fi
# A failed run may still have written a record, so the guard runs either way.
rc=0
uv run recoverable experiment "${args[@]}" || rc=$?
uv run recoverable ledger-guard --base origin/main
exit "$rc"
