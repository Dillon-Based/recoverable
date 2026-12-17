import datetime

import pytest

from recoverable.adapters.github import GithubError, list_completed_runs
from recoverable.adapters.ledger_store import write_sli_file
from recoverable.core.model.slo import WorkflowRun
from recoverable.core.slo import harvest_points, parse_points, points_to_bytes
from tests.support.github_replay import Replay

pytestmark = pytest.mark.p1

DAY = datetime.date(2026, 12, 10)
RUNS = "/repos/octo/demo/actions/workflows/resilience-check.yml/runs?status=completed&created=2026-12-10&per_page=100"

THRESHOLD_S = 120


def run(run_id, conclusion, seconds):
    start = datetime.datetime(2026, 12, 10, 10, tzinfo=datetime.UTC)
    return WorkflowRun(
        id=run_id,
        conclusion=conclusion,
        run_started_at=start,
        updated_at=start + datetime.timedelta(seconds=seconds),
    )


def by(points, sli):
    return {p.run_id: p for p in points if p.sli == sli}


def test_latency_is_good_strictly_under_the_threshold():
    latency = by(
        harvest_points(
            [run(1, "success", 119), run(2, "success", 121), run(3, "success", THRESHOLD_S)], DAY, THRESHOLD_S
        ),
        "check-latency",
    )
    assert (latency[1].good, latency[2].good, latency[3].good) == (True, False, False)
    assert latency[1].value == 119 and latency[2].value == 121
    assert latency[1].day == DAY and latency[1].as_of.isoformat() == "2026-12-10T10:01:59+00:00"


def test_a_failed_run_is_a_bad_success_and_still_has_a_latency_point():
    points = harvest_points([run(1, "failure", 30)], DAY, 120)
    assert by(points, "check-success")[1].good is False
    assert by(points, "check-success")[1].value == 0
    assert by(points, "check-latency")[1].good is True


def test_a_cancelled_or_skipped_run_has_no_points():
    assert harvest_points([run(1, "cancelled", 5), run(2, "skipped", 1)], DAY, 120) == ()


def test_the_threshold_is_an_argument():
    assert by(harvest_points([run(1, "success", 60)], DAY, 30), "check-latency")[1].good is False


def test_fixture_pages_give_exactly_the_expected_points():
    replay = Replay("http://api", {("GET", RUNS): ["runs-page-one"], ("GET", RUNS + "&page=2"): ["runs-page-two"]})
    runs = list_completed_runs("octo/demo", "resilience-check.yml", DAY, "tok", "http://api", replay.urlopen)
    points = parse_points(points_to_bytes(harvest_points(runs, DAY, 120)))
    assert [r.id for r in runs] == [101, 102, 103, 104, 105]
    assert {(p.sli, p.run_id, p.good) for p in points} == {
        ("check-latency", 101, True),
        ("check-latency", 102, False),
        ("check-latency", 103, True),
        ("check-success", 101, True),
        ("check-success", 102, True),
        ("check-success", 103, False),
    }
    assert set(replay.tokens) == {"Bearer tok"}


def test_no_runs_is_an_empty_file(tmp_path):
    replay = Replay("http://api", {("GET", RUNS): ["runs-empty"]})
    runs = list_completed_runs("octo/demo", "resilience-check.yml", DAY, "tok", "http://api", replay.urlopen)
    path = write_sli_file(tmp_path / "sli", DAY, points_to_bytes(harvest_points(runs, DAY, 120)))
    assert path.name == "2026-12-10.jsonl" and path.read_bytes() == b""


def test_the_writer_never_touches_an_existing_file(tmp_path):
    write_sli_file(tmp_path, DAY, b"first\n")
    with pytest.raises(FileExistsError):
        write_sli_file(tmp_path, DAY, b"second\n")
    assert (tmp_path / "2026-12-10.jsonl").read_bytes() == b"first\n"


def test_a_next_page_off_the_api_root_is_refused():
    replay = Replay("http://api", {("GET", RUNS): ["runs-offsite-next"]})
    with pytest.raises(GithubError, match="outside"):
        list_completed_runs("octo/demo", "resilience-check.yml", DAY, "tok", "http://api", replay.urlopen)


def test_a_refusal_is_a_github_error():
    replay = Replay("http://api", {})
    with pytest.raises(GithubError, match="404"):
        list_completed_runs("octo/demo", "resilience-check.yml", DAY, "tok", "http://api", replay.urlopen)
