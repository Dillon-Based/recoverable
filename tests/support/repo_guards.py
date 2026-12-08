"""Pure-ish checks over the repository.

The ledger append-only guard (P0-002) is product code:
`recoverable.adapters.ledger_guard`.

- `fixture_leaks`: P1-024 / R-025. Scrubbed fixtures carry no real AWS account id
  (the scrub placeholder is 000000000000) and no secret-shaped value.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from recoverable.core.fixture_scrubber import REDACTED, sensitive_locations, sensitive_secrets

SCRUBBED_ACCOUNT_ID = "000000000000"
_ACCOUNT_ID = re.compile(r"(?<!\d)\d{12}(?!\d)")
# A source hash can hold 12 digits in a row by chance.
_SHA256 = re.compile(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")
_SECRET_PATTERNS = {
    "aws-access-key-id": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "aws-secret-access-key": re.compile(r"(?i)aws_secret_access_key\W{0,3}[A-Za-z0-9/+=]{40}"),
    "aws-session-token": re.compile(r"(?i)aws_session_token\W{0,3}[A-Za-z0-9/+=]{100,}"),
    "private-key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
}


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
            for match in _ACCOUNT_ID.finditer(_SHA256.sub("", line)):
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
