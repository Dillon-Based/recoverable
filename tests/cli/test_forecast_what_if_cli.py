"""`recoverable forecast --what-if`: the with- and without-fallback comparison, and the export that shows it."""

from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml

from recoverable.adapters.ledger_store import load_records, load_what_if
from tests.support import forecast_oracle
from tests.support.base_dir import base_dir

ROOT = Path(__file__).resolve().parents[2]
WHAT_IF = ROOT / "what-if"
RECORD = "redis-fallback.jsonl"
COMPARISON = "redis-fallback-forecast.json"
LEDGER = ROOT / "evidence/ledger"
SIDES = ("without_fallback", "with_fallback")

pytestmark = pytest.mark.p1


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", "from recoverable.cli.main import main; main()", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


def _inputs(tmp_path: Path) -> Path:
    """A copy of the committed what-if inputs, without the comparison."""
    return Path(shutil.copytree(WHAT_IF, tmp_path / "what-if", ignore=shutil.ignore_patterns(COMPARISON)))


def _base(tmp_path: Path) -> Path:
    """A base checkout holding the real Evidence Ledger, cost model and observed edges."""
    return base_dir(tmp_path, ledger=LEDGER, observed=ROOT / "state/observed.json", catalog=ROOT / "services.yaml")


def _edit(path: Path, change: Callable[[dict], object]) -> None:
    document = json.loads(path.read_bytes())
    change(document)
    path.write_text(json.dumps(document), encoding="utf-8")


def _committed() -> dict:
    return json.loads((WHAT_IF / COMPARISON).read_bytes())


def _add_redis_record(base: Path, started_at: str, record_id: str) -> None:
    """A copy of the hypothetical record, placed in the base's ledger as if an Experiment had written it."""
    document = json.loads((WHAT_IF / RECORD).read_bytes())
    document["record_id"] = record_id
    document["body"]["started_at"] = document["recorded_at"] = started_at
    (base / "evidence/ledger/2026/added.jsonl").write_text(json.dumps(document), encoding="utf-8")


@pytest.mark.covers("15.7:AC-3")
def test_two_runs_over_the_real_ledger_write_the_committed_bytes(tmp_path):
    directory = _inputs(tmp_path)
    for _ in range(2):
        done = _cli("forecast", "--what-if", str(directory))
        assert done.returncode == 0, done.stderr
        assert (directory / COMPARISON).read_bytes() == (WHAT_IF / COMPARISON).read_bytes()


def test_a_redis_record_after_as_of_changes_nothing(tmp_path):
    directory, base = _inputs(tmp_path), _base(tmp_path)
    _add_redis_record(base, "2026-12-20T00:00:00Z", "01MB0000000000000000000000")
    done = _cli("forecast", "--what-if", str(directory), "--base", str(base))

    assert done.returncode == 0, done.stderr
    assert (directory / COMPARISON).read_bytes() == (WHAT_IF / COMPARISON).read_bytes()


def test_a_ledger_record_newer_than_the_hypothetical_one_is_refused(tmp_path):
    directory, base = _inputs(tmp_path), _base(tmp_path)
    _add_redis_record(base, "2026-12-14T12:00:00Z", "01MB0000000000000000000000")
    done = _cli("forecast", "--what-if", str(directory), "--base", str(base))

    assert done.returncode == 1
    assert str(directory / RECORD) in done.stderr
    assert not (directory / COMPARISON).exists()


def _two_records(path: Path) -> None:
    path.write_bytes(path.read_bytes() * 2)


BAD_INPUTS: dict[str, tuple[str, Callable[[Path], object]]] = {
    "no-record": (RECORD, Path.unlink),
    "malformed-record": (RECORD, lambda p: p.write_text("{")),
    "two-records": (RECORD, _two_records),
    "not-redis": (RECORD, lambda p: _edit(p, lambda d: d["body"].update(target_component="postgres"))),
    "aborted": (RECORD, lambda p: _edit(p, lambda d: d["body"].update(aborted=True))),
    "failed": (RECORD, lambda p: _edit(p, lambda d: d["body"]["results"][0].update(passed=False))),
    "stamps-a-control": (RECORD, lambda p: _edit(p, lambda d: d.update(controls=["dora:Art.24"]))),
    "after-as-of": (RECORD, lambda p: _edit(p, lambda d: d.update(recorded_at="2026-12-16T00:00:00Z"))),
    "no-as-of": ("as_of", Path.unlink),
    "malformed-as-of": ("as_of", lambda p: p.write_text("tomorrow\n")),
    "no-base-plan": ("base-plan.json", Path.unlink),
    "malformed-head-plan": ("head-plan.json", lambda p: p.write_text("[]")),
}


@pytest.mark.parametrize("case", BAD_INPUTS)
def test_a_bad_what_if_input_exits_1_naming_it_and_writes_nothing(tmp_path, case):
    directory = _inputs(tmp_path)
    name, damage = BAD_INPUTS[case]
    damage(directory / name)
    done = _cli("forecast", "--what-if", str(directory))

    assert done.returncode == 1, done.stderr
    assert str(directory / name) in done.stderr
    assert not (directory / COMPARISON).exists()


@pytest.mark.parametrize(
    "extra",
    [
        ("pending",),
        ("--merge-commit", "a" * 40),
        ("--base-plan", "base.json"),
        ("--head-plan", "head.json"),
        ("--as-of", "2026-12-15T00:00:00Z"),
    ],
    ids=lambda extra: extra[0],
)
def test_what_if_refuses_the_recording_arguments(tmp_path, extra):
    directory = _inputs(tmp_path)
    # `pending` is positional, so it goes first; after `--what-if DIR` or before it is the same to argparse.
    done = _cli("forecast", *extra, "--what-if", str(directory))

    assert done.returncode == 2
    assert f"--what-if takes no {extra[0]}" in done.stderr
    assert not (directory / COMPARISON).exists()


def test_pending_after_what_if_is_refused_too():
    done = _cli("forecast", "--what-if", "pending")

    assert done.returncode == 2 and "--what-if takes no pending" in done.stderr


@pytest.mark.covers("15.7:AC-1")
def test_the_oracle_recomputes_both_expected_costs_and_the_difference():
    comparison, what_if = _committed(), load_what_if(WHAT_IF)
    cost_model = yaml.safe_load((ROOT / "cost-model.yaml").read_text(encoding="utf-8"))
    records = {record.record_id: record for record in load_records(LEDGER)}
    records[what_if.record.record_id] = what_if.record

    expected = {}
    for name in SIDES:
        side = comparison[name]
        entries = side["durations"]
        for entry in entries:
            recomputed = forecast_oracle.recompute(entry, records, cost_model, [50.0])
            assert forecast_oracle.figures(entry) == recomputed
            assert forecast_oracle.breach_figures(entry) == forecast_oracle.breach(recomputed, 50.0)
        money = forecast_oracle.money_figures(entries, cost_model, side["tier"], irreversible=False)
        expected[name] = tuple(round(value, 2) for value in money["expected"])
        assert (side["cost"]["expected"]["low"], side["cost"]["expected"]["high"]) == expected[name]
        breaches = forecast_oracle.service_breaches(entries, {"make-a-payment": 50.0})["make-a-payment"]
        (service,) = side["cost"]["services"]
        assert service["business_service"] == "make-a-payment"
        assert {s: (service[s]["low_s"], service[s]["high_s"]) for s in breaches} == breaches

    without, with_fallback = (expected[name] for name in SIDES)
    difference = sorted(round(without[end] - with_fallback[end], 2) for end in (0, 1))
    assert [comparison["difference"]["low"], comparison["difference"]["high"]] == difference
    assert [comparison[name]["tier"] for name in SIDES] == ["medium", "low"]


@pytest.mark.covers("15.7:AC-2")
def test_the_hypothetical_duration_is_the_slowest_measured_passing_recovery_and_the_redis_anchor():
    what_if = load_what_if(WHAT_IF)
    records = load_records(LEDGER)
    passing = [
        result.disruption_duration_s
        for record in records
        if record.kind == "experiment" and record.body.started_at <= what_if.as_of
        for result in record.body.results
        if result.passed
    ]

    assert [r.disruption_duration_s for r in what_if.record.body.results] == [max(passing)]
    together = [*records, what_if.record]
    assert forecast_oracle.expected_anchor(together, "redis", what_if.as_of) == what_if.record.record_id
    assert what_if.record.record_id not in {record.record_id for record in records}


def _export(tmp_path: Path, name: str, fallback: Path) -> subprocess.CompletedProcess[str]:
    return _cli("report", "--as-of", "2026-12-15T12:00:00Z", "--fallback", str(fallback), "--out", str(tmp_path / name))


def _site_data(tmp_path: Path, name: str, fallback: Path) -> dict:
    done = _export(tmp_path, name, fallback)
    assert done.returncode == 0, done.stderr
    return json.loads((tmp_path / name / "data/site-data.json").read_bytes())


@pytest.mark.covers("15.7:AC-4", "15.7:AC-5")
def test_the_comparison_adds_only_the_fallback_field_and_only_its_duration_is_hypothetical(tmp_path):
    present = _site_data(tmp_path, "present", WHAT_IF / COMPARISON)
    absent = _site_data(tmp_path, "absent", tmp_path / "missing.json")
    fallback = present.pop("fallback")

    assert absent.pop("fallback") is None
    assert present == absent
    labelled = {
        (side, scenario)
        for side in SIDES
        for pair in fallback[side]["pairs"]
        for scenario in ("contained", "likely", "bad")
        if pair[scenario]["source"]["label"] == "hypothetical"
    }
    assert labelled == {("with_fallback", "contained")}
    assert json.dumps([present, fallback]).count('"hypothetical"') == 1


def test_a_malformed_comparison_file_stops_the_export(tmp_path):
    bad = tmp_path / "comparison.json"
    bad.write_text("{}", encoding="utf-8")
    done = _export(tmp_path, "site", bad)

    assert done.returncode == 1 and str(bad) in done.stderr
    assert not (tmp_path / "site").exists()


def _callers(name: str) -> set[str]:
    """`module:function` of every call of `name` under `src/`."""
    found = set()
    for path in (ROOT / "src/recoverable").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for function in (node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)):
            for node in ast.walk(function):
                if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None)) == name:
                    found.add(f"{path.relative_to(ROOT / 'src/recoverable').as_posix()}:{function.name}")
    return found


@pytest.mark.covers("15.7:AC-6")
def test_only_assess_and_cli_forecast_score_and_only_what_if_loads_the_hypothetical_record():
    assert _callers("score") == {"core/check.py:assess", "cli/forecast.py:forecast", "cli/forecast.py:what_if"}
    assert _callers("load_what_if") == {"cli/forecast.py:what_if"}
