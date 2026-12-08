"""Repository guards: ledger append-only history (P0-002) and scrubbed fixtures (P1-024)."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.support.repo_guards import (
    ShallowHistoryError,
    fixture_leaks,
    ledger_history_violations,
)

GIT_IDENTITY = ["-c", "user.name=recoverable-tests", "-c", "user.email=tests@example.invalid"]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *GIT_IDENTITY, *args], check=True, capture_output=True)


@pytest.fixture
def commit_file(tmp_path: Path) -> Callable[..., Path]:
    """A throwaway git repo in tmp_path; returns a function that writes and commits one file."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "--quiet", "--initial-branch=main")

    def commit(relpath: str, content: str | None) -> Path:
        target = repo / relpath
        if content is None:
            _git(repo, "rm", "--quiet", relpath)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            _git(repo, "add", relpath)
        _git(repo, "commit", "--quiet", "-m", f"touch {relpath}")
        return repo

    return commit


# --- P0-002: evidence/ledger and slo/sli are append-only -------------------


@pytest.mark.p0
def test_this_repository_never_rewrote_ledger_or_sli_history(repo_root: Path) -> None:
    assert ledger_history_violations(repo_root) == []


@pytest.mark.p0
def test_adding_new_ledger_files_is_allowed(commit_file: Callable[..., Path]) -> None:
    commit_file("evidence/ledger/2026-12-07T120000Z-redis.json", "{}")
    repo = commit_file("slo/sli/2026-12-07.jsonl", "{}\n")

    assert ledger_history_violations(repo) == []


@pytest.mark.p0
@pytest.mark.parametrize(
    "change, expected_status",
    [
        ("modify", "M"),
        ("delete", "D"),
    ],
)
def test_rewriting_a_ledger_file_is_reported(
    commit_file: Callable[..., Path], change: str, expected_status: str
) -> None:
    path = "evidence/ledger/2026-12-07T120000Z-redis.json"
    commit_file(path, '{"passed": false}')
    repo = commit_file(path, '{"passed": true}' if change == "modify" else None)

    violations = ledger_history_violations(repo)

    assert f"{expected_status}\t{path}" in violations


@pytest.mark.p1
def test_guard_refuses_to_pass_on_a_shallow_clone(
    commit_file: Callable[..., Path], tmp_path: Path
) -> None:
    commit_file("README.md", "one")
    origin = commit_file("README.md", "two")
    shallow = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "--quiet", "--depth", "1", f"file://{origin}", str(shallow)],
        check=True,
        capture_output=True,
    )

    with pytest.raises(ShallowHistoryError, match="fetch-depth: 0"):
        ledger_history_violations(shallow)


# --- P1-024: fixtures are scrubbed ----------------------------------------


@pytest.mark.p1
def test_checked_in_fixtures_carry_no_account_id_or_secret(repo_root: Path) -> None:
    assert fixture_leaks(repo_root / "tests" / "fixtures") == []


# Secret-shaped samples are assembled at runtime so no literal in this file
# trips the repository's own secret scan (gitleaks in CI).
_FAKE_ACCESS_KEY_ID = "AKIA" + "Z" * 16
_FAKE_KEY_HEADER = "-----BEGIN " + "RSA PRIVATE KEY-----"


@pytest.mark.p1
@pytest.mark.parametrize(
    "content, expected",
    [
        ('{"account": "000000000000"}', []),
        ('{"arn": "arn:aws:iam::123456789012:role/x"}', ["plan.json:1: account-id"]),
        (f'{{"key": "{_FAKE_ACCESS_KEY_ID}"}}', ["plan.json:1: aws-access-key-id"]),
        ('{"start_ms": 1733572800000}', []),
        (_FAKE_KEY_HEADER, ["plan.json:1: private-key"]),
    ],
    ids=["scrubbed-placeholder", "real-account-id", "access-key-id", "13-digit-timestamp", "private-key"],
)
def test_fixture_scan_flags_unscrubbed_values(
    tmp_path: Path, content: str, expected: list[str]
) -> None:
    (tmp_path / "plan.json").write_text(content, encoding="utf-8")

    assert fixture_leaks(tmp_path) == expected


@pytest.mark.p1
def test_fixture_scan_reports_terraform_locations_without_values(tmp_path: Path) -> None:
    import json

    fixture = tmp_path / "state.json"
    document = {"resources": [{"type": "random_password", "instances": [{
        "attributes": {"result": "generated-secret", "nested": {"token": "other-secret"}},
        "sensitive_attributes": [["nested", "token"]],
    }]}]}
    fixture.write_text(json.dumps(document), encoding="utf-8")
    findings = fixture_leaks(tmp_path)
    assert findings == [
        "state.json:/resources/0/instances/0/attributes/result: password-result",
        "state.json:/resources/0/instances/0/attributes/nested/token: terraform-sensitive",
    ]
    assert "secret" not in " ".join(findings)
    from recoverable.core.fixture_scrubber import scrub_terraform_json
    fixture.write_text(json.dumps(scrub_terraform_json(document)), encoding="utf-8")
    assert fixture_leaks(tmp_path) == []


@pytest.mark.p1
def test_fixture_scan_redacts_secrets_from_json_pointer(tmp_path: Path) -> None:
    import json

    fixture = tmp_path / "plan.json"
    fixture.write_text(json.dumps({
        "outputs": {"x": {"value": "secret/key~part", "sensitive": True}},
        "secret/key~part": {"value": "another-secret", "sensitive": True},
    }), encoding="utf-8")
    findings = fixture_leaks(tmp_path)
    assert findings == [
        "plan.json:/outputs/x/value: terraform-sensitive",
        "plan.json:/[REDACTED]/value: terraform-sensitive",
    ]
    assert "secret/key~part" not in str(findings)
