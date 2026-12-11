"""`recoverable slo harvest`: one create-only file per day, and loud failures."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from recoverable.core.slo import parse_points
from tests.support.github_replay import Replay

ROOT = Path(__file__).resolve().parents[2]
SLOS = ROOT / "slo/slos.yaml"
RUNS = "/repos/octo/demo/actions/workflows/resilience-check.yml/runs?status=completed&created=2026-12-10&per_page=100"

pytestmark = pytest.mark.p1


def _run(out: Path, api: str | None, token: str | None = "tok", repo: str | None = "octo/demo", slos: Path = SLOS):
    env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "GITHUB_API_URL", "GITHUB_REPOSITORY")}
    if token:
        env["GITHUB_TOKEN"] = token
    if api:
        env["GITHUB_API_URL"] = api
    if repo:
        env["GITHUB_REPOSITORY"] = repo
    return subprocess.run(
        [sys.executable, "-c", "from recoverable.cli.main import main; main()", "slo", "harvest",
         "--day", "2026-12-10", "--slos", str(slos), "--out", str(out)],
        cwd=ROOT, capture_output=True, text=True, env=env,
    )


def _serve(routes):
    replay = Replay("", routes)
    server, api = replay.serve()
    return replay, api, server


def test_harvest_writes_the_days_points_and_a_second_run_leaves_the_file_alone(tmp_path):
    replay, api, server = _serve({("GET", RUNS): ["runs-page-one"], ("GET", RUNS + "&page=2"): ["runs-page-two"]})
    out = tmp_path / "sli"
    try:
        first = _run(out, api)
        before = (out / "2026-12-10.jsonl").read_bytes()
        calls = len(replay.requests)
        second = _run(out, api)
    finally:
        server.shutdown()
    assert first.returncode == 0, first.stderr
    assert len(parse_points(before)) == 6
    assert second.returncode == 1 and "2026-12-10.jsonl" in second.stderr and "Traceback" not in second.stderr
    assert (out / "2026-12-10.jsonl").read_bytes() == before
    assert len(replay.requests) == calls  # no API call on the second run


def test_no_runs_writes_an_empty_file(tmp_path):
    _, api, server = _serve({("GET", RUNS): ["runs-empty"]})
    try:
        result = _run(tmp_path, api)
    finally:
        server.shutdown()
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "2026-12-10.jsonl").read_bytes() == b""


def test_an_api_refusal_writes_nothing(tmp_path):
    _, api, server = _serve({("GET", RUNS): ["forbidden"]})
    try:
        result = _run(tmp_path, api)
    finally:
        server.shutdown()
    assert result.returncode == 1 and "403" in result.stderr and "Traceback" not in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_a_missing_token_writes_nothing(tmp_path):
    result = _run(tmp_path, "http://127.0.0.1:9", token=None)
    assert result.returncode == 1 and "GITHUB_TOKEN" in result.stderr and "Traceback" not in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_an_unusable_slo_file_names_the_file(tmp_path):
    result = _run(tmp_path, "http://127.0.0.1:9", slos=tmp_path / "nope.yaml")
    assert result.returncode == 1 and "nope.yaml" in result.stderr and "Traceback" not in result.stderr
