#!/usr/bin/env bash
# Build the report for GitHub Pages into site/ (epic-demo-and-report R1, R3; spine AD-5).
# `as_of` is the HEAD commit time in UTC, so the same commit gives the same page.
# The Pages workflow runs this script; run it locally to see the page it publishes.
set -euo pipefail
cd "$(dirname "$0")/.."

as_of="$(TZ=UTC git show -s --format=%cd --date=format-local:%Y-%m-%dT%H:%M:%SZ HEAD)"
uv run recoverable report --as-of "$as_of" "$@"
