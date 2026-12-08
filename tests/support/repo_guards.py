"""Pure-ish checks over the repository, shared by tests and (later) writers.

- `ledger_history_violations`: P0-002 / AD-6. Ledger and SLI files are append-only:
  never modified, renamed or deleted anywhere in git history.
- `fixture_leaks`: P1-024 / R-025. Scrubbed fixtures carry no real AWS account id
  (the scrub placeholder is 000000000000) and no secret-shaped value.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from recoverable.core.fixture_scrubber import REDACTED, sensitive_locations, sensitive_secrets

APPEND_ONLY_PATHS = ("evidence/ledger", "slo/sli")

SCRUBBED_ACCOUNT_ID = "000000000000"
_ACCOUNT_ID = re.compile(r"(?<!\d)\d{12}(?!\d)")
_SECRET_PATTERNS = {
    "aws-access-key-id": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "aws-secret-access-key": re.compile(r"(?i)aws_secret_access_key\W{0,3}[A-Za-z0-9/+=]{40}"),
    "aws-session-token": re.compile(r"(?i)aws_session_token\W{0,3}[A-Za-z0-9/+=]{100,}"),
    "private-key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
}


class ShallowHistoryError(RuntimeError):
    """The history guard cannot prove anything on a shallow clone."""


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def ledger_history_violations(repo: Path) -> list[str]:
    """Return every commit/path that modified, renamed or deleted an append-only file.

    Runs the exact oracle from the test design:
    `git log --diff-filter=DMR -- evidence/ledger slo/sli` must be empty.
    """
    if _git(repo, "rev-parse", "--is-shallow-repository").strip() == "true":
        raise ShallowHistoryError(
            f"{repo} is a shallow clone; fetch full history (actions/checkout fetch-depth: 0)"
        )
    out = _git(
        repo,
        "log",
        "--diff-filter=DMR",
        "--name-status",
        "--format=commit %H",
        "--",
        *APPEND_ONLY_PATHS,
    )
    return [line for line in out.splitlines() if line.strip()]


def fixture_leaks(root: Path) -> list[str]:
    """Return `path:line: kind` for every unscrubbed account id or secret under `root`."""
    findings: list[str] = []
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        rel = path.relative_to(root)
        for lineno, line in enumerate(text.splitlines(), start=1):
            for match in _ACCOUNT_ID.finditer(line):
                if match.group() != SCRUBBED_ACCOUNT_ID:
                    findings.append(f"{rel}:{lineno}: account-id")
            for kind, pattern in _SECRET_PATTERNS.items():
                if pattern.search(line):
                    findings.append(f"{rel}:{lineno}: {kind}")
        if path.suffix.lower() == ".json":
            try:
                document = json.loads(text)
            except (ValueError, RecursionError):
                continue
            locations = sensitive_locations(document)
            secrets = sorted(sensitive_secrets(locations), key=lambda secret: (-len(secret), secret))
            for location, value, kind in locations:
                if value is None or value == REDACTED:
                    continue
                parts = []
                for part in location:
                    segment = str(part)
                    for secret in secrets:
                        segment = segment.replace(secret, REDACTED)
                    parts.append(segment.replace("~", "~0").replace("/", "~1"))
                pointer = "".join("/" + part for part in parts)
                findings.append(f"{rel}:{pointer or '/'}: {kind}")
    return findings
