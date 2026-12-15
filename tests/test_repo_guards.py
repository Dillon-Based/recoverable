"""Repository guards: ledger append-only history (P0-002) and scrubbed fixtures (P1-024)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from recoverable.adapters.ledger_guard import ShallowHistoryError, history_violations
from tests.builders import forecast_file
from tests.support.git_repo import commit_all, git, init_repo, write
from tests.support.repo_guards import fixture_leaks


@pytest.fixture
def commit_file(tmp_path: Path) -> Callable[..., Path]:
    """A throwaway git repo in tmp_path; returns a function that writes and commits one file."""
    repo = init_repo(tmp_path / "repo")

    def commit(relpath: str, content: str | None) -> Path:
        if content is None:
            git(repo, "rm", "--quiet", relpath)
        else:
            write(repo, relpath, content)
        commit_all(repo, f"touch {relpath}")
        return repo

    return commit


# --- P0-002: evidence/ledger and slo/sli are append-only -------------------


@pytest.mark.p0
@pytest.mark.covers("2.4:AC-2")
def test_this_repository_never_rewrote_ledger_or_sli_history(repo_root: Path) -> None:
    assert history_violations(repo_root) == []


@pytest.mark.p0
def test_adding_new_ledger_files_is_allowed(commit_file: Callable[..., Path]) -> None:
    commit_file("evidence/ledger/2026-12-07T120000Z-redis.json", "{}")
    repo = commit_file("slo/sli/2026-12-07.jsonl", "{}\n")

    assert history_violations(repo) == []


@pytest.mark.p0
@pytest.mark.parametrize(
    ("change", "expected_status"),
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

    violations = history_violations(repo)

    assert f"{expected_status}\t{path}" in violations


@pytest.mark.p0
def test_renaming_a_ledger_file_is_reported(commit_file: Callable[..., Path]) -> None:
    old = "evidence/ledger/2026-12-07T120000Z-redis.json"
    new = "evidence/ledger/2026-12-07T120000Z-postgres.json"
    repo = commit_file(old, '{"passed": false}')
    git(repo, "mv", old, new)
    commit_all(repo)

    assert f"R100\t{old}\t{new}" in history_violations(repo)


@pytest.mark.p0
def test_an_edit_made_only_in_a_merge_commit_is_reported(
    commit_file: Callable[..., Path],
) -> None:
    path = "evidence/ledger/2026-12-07T120000Z-redis.json"
    repo = commit_file(path, '{"passed": false}')
    git(repo, "checkout", "--quiet", "-b", "side")
    commit_file("side.txt", "side")
    git(repo, "checkout", "--quiet", "main")
    commit_file("main.txt", "main")
    git(repo, "merge", "--quiet", "--no-commit", "side")
    write(repo, path, '{"passed": true}')
    commit_all(repo, "merge side")

    assert f"M\t{path}" in history_violations(repo)


@pytest.mark.p0
def test_a_merge_that_drops_the_other_sides_ledger_file_is_reported(
    commit_file: Callable[..., Path],
) -> None:
    path = "evidence/ledger/2026-12-07T120000Z-redis.json"
    repo = commit_file("README.md", "one")
    git(repo, "branch", "side")
    commit_file(path, "{}")
    git(repo, "checkout", "--quiet", "side")
    commit_file("side.txt", "side")
    # The result matches `side` on the ledger paths, which history simplification likes to drop.
    git(repo, "merge", "--quiet", "--no-commit", "main")
    git(repo, "rm", "--quiet", "--force", path)
    commit_all(repo, "merge main")

    assert f"D\t{path}" in history_violations(repo)


@pytest.mark.p1
def test_guard_refuses_to_pass_on_a_shallow_clone(commit_file: Callable[..., Path], tmp_path: Path) -> None:
    commit_file("README.md", "one")
    origin = commit_file("README.md", "two")
    git(tmp_path, "clone", "--quiet", "--depth", "1", f"file://{origin}", "shallow")

    with pytest.raises(ShallowHistoryError, match="fetch-depth: 0"):
        history_violations(tmp_path / "shallow")


# --- P1-024: fixtures are scrubbed ----------------------------------------


@pytest.mark.p1
@pytest.mark.covers("1.13:AC-2")
def test_checked_in_fixtures_carry_no_account_id_or_secret(repo_root: Path) -> None:
    assert fixture_leaks(repo_root / "tests" / "fixtures") == []


# Secret-shaped samples are assembled at runtime so no literal in this file
# trips the repository's own secret scan (gitleaks in CI).
_FAKE_ACCESS_KEY_ID = "AKIA" + "Z" * 16
_FAKE_KEY_HEADER = "-----BEGIN " + "RSA PRIVATE KEY-----"


@pytest.mark.p1
@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ('{"account": "000000000000"}', []),
        ('{"arn": "arn:aws:iam::123456789012:role/x"}', ["plan.json:1: account-id"]),
        (f'{{"key": "{_FAKE_ACCESS_KEY_ID}"}}', ["plan.json:1: aws-access-key-id"]),
        ('{"start_ms": 1733572800000}', []),
        (_FAKE_KEY_HEADER, ["plan.json:1: private-key"]),
        ('{"sha256": "' + "a" * 26 + "123456789012" + "b" * 26 + '"}', []),
        ('{"name": "bucket-a123456789012b"}', ["plan.json:1: account-id"]),
    ],
    ids=[
        "scrubbed-placeholder",
        "real-account-id",
        "access-key-id",
        "13-digit-timestamp",
        "private-key",
        "digits-inside-a-sha256",
        "digits-between-letters",
    ],
)
@pytest.mark.covers("1.13:AC-2")
def test_fixture_scan_flags_unscrubbed_values(tmp_path: Path, content: str, expected: list[str]) -> None:
    (tmp_path / "plan.json").write_text(content, encoding="utf-8")

    assert fixture_leaks(tmp_path) == expected


@pytest.mark.p1
@pytest.mark.covers("1.13:AC-2")
def test_fixture_scan_reports_terraform_locations_without_values(tmp_path: Path) -> None:
    import json

    fixture = tmp_path / "state.json"
    document = {
        "resources": [
            {
                "type": "random_password",
                "instances": [
                    {
                        "attributes": {"result": "generated-secret", "nested": {"token": "other-secret"}},
                        "sensitive_attributes": [["nested", "token"]],
                    }
                ],
            }
        ]
    }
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
@pytest.mark.covers("1.13:AC-2")
def test_fixture_scan_redacts_secrets_from_json_pointer(tmp_path: Path) -> None:
    import json

    fixture = tmp_path / "plan.json"
    fixture.write_text(
        json.dumps(
            {
                "outputs": {"x": {"value": "secret/key~part", "sensitive": True}},
                "secret/key~part": {"value": "another-secret", "sensitive": True},
            }
        ),
        encoding="utf-8",
    )
    findings = fixture_leaks(tmp_path)
    assert findings == [
        "plan.json:/outputs/x/value: terraform-sensitive",
        "plan.json:/[REDACTED]/value: terraform-sensitive",
    ]
    assert "secret/key~part" not in str(findings)


@pytest.mark.p0
@pytest.mark.covers("15.1:verify")
def test_history_flags_an_edited_forecast(commit_file, repo_root):
    source = forecast_file(repo_root)
    path = f"evidence/ledger/2026/{source.name}"
    content = source.read_text(encoding="utf-8")
    repo = commit_file(path, content)
    assert history_violations(repo) == []
    commit_file(path, content.replace('"pr": 42', '"pr": 43'))
    assert f"M\t{path}" in history_violations(repo)
