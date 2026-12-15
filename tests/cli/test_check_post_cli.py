"""`recoverable check --post-to`: posts once through the API root in the environment, and fails loudly."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from tests.support.base_dir import base_dir
from tests.support.github_replay import COMMENTS, LABELS, Replay

ROOT = Path(__file__).resolve().parents[2]
GRAPH = ROOT / "tests/fixtures/discovery/graph.json"
LEDGER = ROOT / "tests/fixtures/ledgers/full-coverage-one-failed"
CATALOG = ROOT / "tests/fixtures/services-180.yaml"
MARKER = "<!-- recoverable:resilience-check -->"
LIST = f"{COMMENTS}?per_page=100"
LABELS_LIST = f"{LABELS}?per_page=100"

pytestmark = pytest.mark.p1


def _run(api: str | None, token: str | None = "tok", ledger: Path = LEDGER) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "GITHUB_API_URL")}
    if token:
        env["GITHUB_TOKEN"] = token
    if api:
        env["GITHUB_API_URL"] = api
    with tempfile.TemporaryDirectory() as directory:
        return subprocess.run(
            [
                sys.executable,
                "-c",
                "from recoverable.cli.main import main; main()",
                "check",
                "--base-graph",
                str(GRAPH),
                "--head-graph",
                str(GRAPH),
                "--catalog",
                str(CATALOG),
                "--as-of",
                "2026-12-07T12:00:00Z",
                "--post-to",
                "octo/demo#7",
                "--base",
                str(base_dir(Path(directory), ledger=ledger)),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            env=env,
        )


def _serve(routes: dict) -> tuple[Replay, str, object]:
    """A local API with `routes`; the pull request has no labels unless `routes` answers its labels call."""
    replay = Replay("", {("GET", LABELS_LIST): ["list-empty"], **routes})
    server, api = replay.serve()
    return replay, api, server


@pytest.mark.covers("6.3:AC-1", "6.5:verify")
def test_first_run_posts_the_printed_comment_once_and_a_rerun_updates_it():
    replay, api, server = _serve(
        {
            ("GET", LIST): ["list-empty", "list-page-one"],
            ("GET", f"{COMMENTS}?per_page=100&page=2"): ["list-page-two"],
            ("POST", COMMENTS): ["create"],
            ("PATCH", "/repos/octo/demo/issues/comments/4242"): ["update"],
        }
    )
    try:
        first = _run(api)
        second = _run(api)
    finally:
        server.shutdown()

    assert first.returncode == second.returncode == 0, first.stderr + second.stderr
    methods = [m for m, _, _ in replay.requests]
    assert methods.count("POST") == 1 and methods.count("PATCH") == 1
    posted = [p for m, _, p in replay.requests if m in ("POST", "PATCH")]
    assert posted[0] == posted[1] == {"body": first.stdout}
    assert first.stdout.startswith(MARKER) and first.stdout == second.stdout


@pytest.mark.covers("6.3:AC-3")
def test_untested_dependencies_are_posted_and_exit_zero(tmp_path):
    replay, api, server = _serve({("GET", LIST): ["list-empty"], ("POST", COMMENTS): ["create"]})
    try:
        result = _run(api, ledger=tmp_path / "no-ledger")
    finally:
        server.shutdown()

    assert result.returncode == 0, result.stderr
    assert "Untested" in result.stdout
    assert replay.requests[-1][2] == {"body": result.stdout}


@pytest.mark.covers("6.3:AC-3")
def test_forbidden_post_exits_one_naming_repo_and_pull_request_without_a_traceback():
    _replay, api, server = _serve({("GET", LIST): ["forbidden"]})
    try:
        result = _run(api)
    finally:
        server.shutdown()

    assert result.returncode == 1
    assert "octo/demo#7" in result.stderr and "403" in result.stderr
    assert "Traceback" not in result.stderr
    assert result.stdout.startswith(MARKER)


@pytest.mark.covers("14.6:verify")
def test_forbidden_labels_exit_one_before_anything_is_printed_or_posted():
    replay, api, server = _serve({("GET", LABELS_LIST): ["forbidden"]})
    try:
        result = _run(api)
    finally:
        server.shutdown()

    assert result.returncode == 1 and result.stdout == ""
    assert "could not read the labels of octo/demo#7" in result.stderr and "403" in result.stderr
    assert "Traceback" not in result.stderr
    assert [(m, t) for m, t, _ in replay.requests] == [("GET", LABELS_LIST)]


def test_unreachable_api_exits_one():
    # Nothing answers, so the labels read is what fails, before anything is printed.
    result = _run("http://127.0.0.1:9")

    assert result.returncode == 1 and result.stdout == ""
    assert "could not read the labels of octo/demo#7" in result.stderr and "Traceback" not in result.stderr


class _GoneAfterLabels(Replay):
    """Answers the labels read, then stops listening, so the post finds the API unreachable."""

    server = None

    def answer(self, method, target, payload, token):
        exchange = super().answer(method, target, payload, token)
        if (method, target) == ("GET", LABELS_LIST):
            self.server.shutdown()  # called from a handler thread, not the serving one
            self.server.server_close()
        return exchange


@pytest.mark.covers("14.6:verify")
def test_labels_read_then_an_unreachable_post_exits_one_after_printing_the_comment():
    replay = _GoneAfterLabels("", {("GET", LABELS_LIST): ["list-empty"]})
    replay.server, api = replay.serve()
    result = _run(api)

    assert result.returncode == 1 and result.stdout.startswith(MARKER)
    assert "octo/demo#7" in result.stderr and "could not read the labels" not in result.stderr
    assert "Traceback" not in result.stderr
    assert [(m, t) for m, t, _ in replay.requests] == [("GET", LABELS_LIST)]


def test_missing_token_exits_one_and_posts_nothing():
    replay, api, server = _serve({})
    try:
        result = _run(api, token=None)
    finally:
        server.shutdown()

    assert result.returncode == 1 and "GITHUB_TOKEN" in result.stderr
    assert replay.requests == []
