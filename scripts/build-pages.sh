#!/usr/bin/env bash
# Build the published site (epic-dashboard R4; spine AD-5, AD-10, AD-13): the Tier 2 dashboard at the
# root and the Jinja report at report/, both from the one site-data.json that `recoverable report`
# writes. `as_of` is the HEAD commit time in UTC, so the same commit gives the same files.
# The Pages workflow and `make demo` run this script; run it locally to see the site they publish.
#   --out DIR      where to write the site (default: site)
#   other options  go to `recoverable report`, for example `--as-of` (`make demo` passes the time now)
set -euo pipefail
cd "$(dirname "$0")/.."

out=site
args=()
as_of_given=""
while (($#)); do
  case "$1" in
    --out) out="${2:?--out needs a directory}"; shift 2 ;;
    --out=*) out="${1#--out=}"; shift ;;
    --as-of) as_of_given=1; args+=("$1" "${2:?--as-of needs a time}"); shift 2 ;;
    *) args+=("$1"); shift ;;
  esac
done
if [[ -z "$as_of_given" ]]; then
  as_of="$(TZ=UTC git show -s --format=%cd --date=format-local:%Y-%m-%dT%H:%M:%SZ HEAD)"
  args+=(--as-of "$as_of")
fi

# The site directory is emptied first, so refuse one that holds the checkout or a directory above it.
mkdir -p "$out"
out="$(cd "$out" && pwd -P)"
root="$(pwd -P)"
if [[ "$out" == "/" || "$out" == "${HOME:-/}" || "$root/" == "$out/"* ]]; then
  echo "build-pages: refusing to empty $out; use a directory of its own" >&2
  exit 1
fi
rm -rf "$out"
mkdir -p "$out"

# The report page and its export go to report/; the dashboard reads a copy of that same export.
uv run recoverable report "${args[@]}" --out "$out/report"
mkdir -p "$out/data"
cp "$out/report/data/site-data.json" "$out/data/site-data.json"

npm --prefix dashboard ci
npm --prefix dashboard run build -- --outDir "$out" --emptyOutDir false
