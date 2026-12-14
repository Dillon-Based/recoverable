"""`recoverable check`: the comment, determinism, no writes and failures."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.builders import component, dependency

ROOT = Path(__file__).resolve().parents[2]
GRAPH = ROOT / "tests/fixtures/discovery/graph.json"
LEDGER = ROOT / "tests/fixtures/ledgers/full-coverage-one-failed"
CATALOG = ROOT / "tests/fixtures/services-180.yaml"
AS_OF = "2026-12-07T12:00:00Z"
MARKER = "<!-- recoverable:resilience-check -->"

pytestmark = pytest.mark.p1


# The committed slo/sli holds real and seeded points that could exhaust a budget one day; pin a missing directory instead.
NO_SLI = ROOT / "tests/fixtures/no-such-sli-dir"


def _run(
    *,
    base: Path = GRAPH,
    head: Path = GRAPH,
    ledger: Path = LEDGER,
    catalog: Path = CATALOG,
    slos: Path | None = None,
    sli: Path = NO_SLI,
) -> subprocess.CompletedProcess[str]:
    extra = ["--slos", str(slos)] if slos is not None else []
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "from recoverable.cli.main import main; main()",
            "check",
            "--base-graph",
            str(base),
            "--head-graph",
            str(head),
            "--ledger",
            str(ledger),
            "--catalog",
            str(catalog),
            "--as-of",
            AS_OF,
            "--sli",
            str(sli),
            *extra,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


def _head(tmp_path: Path) -> Path:
    data = json.loads(GRAPH.read_text(encoding="utf-8"))
    data["components"].append(component("config-svc"))
    for service in ("make-a-payment", "view-balance"):
        data["dependencies"].append(dependency(service, "config-svc"))
    path = tmp_path / "head.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _status() -> str:
    return subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout


@pytest.mark.covers("6.1:AC-1", "11.3:verify")
def test_added_dependency_is_named_in_each_section(tmp_path):
    result = _run(head=_head(tmp_path))
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(f"{MARKER}\n")
    assert (
        result.stdout.splitlines().count("- `config-svc`") == 2
        and "- `config-svc`: `make-a-payment`, `view-balance`" in result.stdout
    )
    assert result.stdout.count("```diff") == 2
    assert "## Policy Findings" in result.stdout
    assert (
        "- `concentration-risk-new-or-widened` (advisory): new Concentration Risk config-svc: make-a-payment, view-balance"
        in result.stdout
    )


def test_rerunning_check_gives_the_same_comment(tmp_path):
    head = _head(tmp_path)
    first = _run(head=head)
    assert first.returncode == 0, first.stderr
    assert _run(head=head).stdout == first.stdout


@pytest.mark.covers("6.1:AC-3")
def test_check_writes_nothing_to_the_checkout(tmp_path):
    head = _head(tmp_path)
    before = _status()
    result = _run(head=head)
    assert result.returncode == 0, result.stderr
    assert _status() == before


@pytest.mark.covers("6.1:AC-2")
def test_identical_graphs_say_there_is_no_change():
    result = _run()
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(MARKER) and "No change" in result.stdout and "##" not in result.stdout


def test_missing_ledger_means_everything_is_untested(tmp_path):
    result = _run(ledger=tmp_path / "none")
    assert result.returncode == 0 and "## Untested Dependencies" in result.stdout


@pytest.mark.parametrize("which", ["missing-base", "bad-head", "missing-catalog", "bad-ledger", "service-absent"])
def test_bad_input_names_the_path_exits_1_and_prints_nothing(tmp_path, which):
    bad = tmp_path / "bad.json"
    bad.write_text("{not valid", encoding="utf-8")
    broken_ledger = tmp_path / "ledger"
    (broken_ledger / "2026").mkdir(parents=True)
    (broken_ledger / "2026/x.jsonl").write_text("{not valid", encoding="utf-8")
    thin = tmp_path / "thin.json"
    data = json.loads(GRAPH.read_text(encoding="utf-8"))
    data["dependencies"] = [d for d in data["dependencies"] if d["business_service"] != "view-balance"]
    thin.write_text(json.dumps(data), encoding="utf-8")
    kwargs, culprit = {
        "missing-base": ({"base": tmp_path / "nope.json"}, tmp_path / "nope.json"),
        "bad-head": ({"head": bad}, bad),
        "missing-catalog": ({"catalog": tmp_path / "nope.yaml"}, tmp_path / "nope.yaml"),
        "bad-ledger": ({"ledger": broken_ledger}, broken_ledger),
        "service-absent": ({"head": thin}, thin),
    }[which]
    result = _run(**kwargs)
    assert result.returncode == 1
    assert result.stdout == ""
    assert str(culprit) in result.stderr and "Traceback" not in result.stderr


def _third_party_head(tmp_path: Path) -> Path:
    data = json.loads(GRAPH.read_text(encoding="utf-8"))
    data["components"].append(component("ledger-api", third_party=True))
    path = tmp_path / "third-party-head.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.mark.covers("11.1:verify")
def test_added_third_party_is_one_advisory_finding_and_exit_0(tmp_path):
    head = _third_party_head(tmp_path)
    before = _status()
    result = _run(head=head)
    assert result.returncode == 0, result.stderr
    assert result.stdout.endswith(
        "## Policy Findings\n\n- `third-party-added` (advisory): added Third-Party Component ledger-api\n"
    )
    assert _status() == before


@pytest.mark.covers("11.1:verify")
def test_no_added_third_party_has_no_policy_section(tmp_path):
    assert "Policy Findings" not in _run().stdout


@pytest.mark.covers("11.1:verify")
def test_bad_policies_folder_or_missing_conftest_exits_1_printing_nothing(tmp_path):
    missing = tmp_path / "nope"
    args = [
        sys.executable,
        "-c",
        "from recoverable.cli.main import main; main()",
        "check",
        "--base-graph",
        str(GRAPH),
        "--head-graph",
        str(GRAPH),
        "--ledger",
        str(LEDGER),
        "--catalog",
        str(CATALOG),
        "--as-of",
        AS_OF,
    ]
    result = subprocess.run([*args, "--policies", str(missing)], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 1 and result.stdout == "" and str(missing) in result.stderr
    import os

    env = {**os.environ, "PATH": ""}
    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, env=env)
    assert result.returncode == 1 and result.stdout == "" and "conftest" in result.stderr


@pytest.mark.covers("11.2:verify")
def test_service_below_80_is_a_named_advisory_finding_and_exit_0(tmp_path):
    result = _run(head=_head(tmp_path))
    assert result.returncode == 0, result.stderr
    assert (
        "- `coverage-below-80` (advisory): Business Service make-a-payment has Coverage 5/7 (71%), below 80%\n"
        "- `coverage-below-80` (advisory): Business Service view-balance has Coverage 3/4 (75%), below 80%\n"
    ) in result.stdout


@pytest.mark.covers("11.2:verify")
def test_services_at_or_above_80_have_no_coverage_finding():
    assert "coverage-below-80" not in _run().stdout


def _catalog_without(tmp_path: Path, field: str) -> Path:
    import yaml

    data = yaml.safe_load(CATALOG.read_text(encoding="utf-8"))
    del data["services"]["view-balance"][field]
    path = tmp_path / "services.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


@pytest.mark.parametrize(("field", "missing"), [("probe", "Probe"), ("impact_tolerance", "Impact Tolerance")])
@pytest.mark.covers("11.4:verify")
def test_catalog_entry_missing_a_field_is_an_advisory_finding_and_exit_0_while_strict_validate_refuses(
    tmp_path, field, missing
):
    catalog = _catalog_without(tmp_path, field)
    result = _run(catalog=catalog)
    assert result.returncode == 0, result.stderr
    assert f"- `catalog-entry-incomplete` (advisory): Business Service view-balance has no {missing}\n" in result.stdout
    strict = subprocess.run(
        [sys.executable, "-c", "from recoverable.cli.main import main; main()", "validate", str(catalog)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert strict.returncode != 0 and "view-balance" in strict.stderr + strict.stdout


@pytest.mark.covers("11.4:verify")
def test_complete_catalog_has_no_catalog_finding():
    assert "catalog-entry-incomplete" not in _run().stdout


def _exhausting_sli(tmp_path: Path) -> Path:
    """20 check-latency points in the window, 2 of them bad: attainment 90% against a 95% target."""
    root = tmp_path / "sli"
    root.mkdir()
    lines = [
        json.dumps(
            {
                "schema_version": 1,
                "sli": "check-latency",
                "day": "2026-12-06",
                "run_id": n + 1,
                "value": 200.0 if n < 2 else 60.0,
                "good": n >= 2,
                "as_of": "2026-12-06T12:00:00Z",
                "seeded": False,
            }
        )
        for n in range(20)
    ]
    (root / "2026-12-06.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return root


@pytest.mark.covers("13.1:AC-2", "13.1:verify")
def test_exhausted_check_latency_adds_the_error_budget_section_and_exits_0(tmp_path):
    before = _status()
    result = _run(sli=_exhausting_sli(tmp_path))
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(f"{MARKER}\nNo change")
    assert (
        "## Error budget\n\n- `check-latency`: attainment 90.0% against a target of 95.0%; budget exhausted\n"
        in result.stdout
    )
    assert "https://github.com/Dillon-Based/recoverable/blob/main/docs/error-budget-policy.md" in result.stdout
    assert _status() == before


@pytest.mark.covers("13.1:verify")
@pytest.mark.parametrize("which", ["missing", "invalid"])
def test_unusable_slo_file_names_the_path_exits_1_and_prints_nothing(tmp_path, which):
    slos = tmp_path / "slos.yaml"
    if which == "invalid":
        slos.write_text("schema_version: 1\nslos: [{id: check-latency}]\n", encoding="utf-8")
    result = _run(slos=slos, sli=_exhausting_sli(tmp_path))
    assert result.returncode == 1
    assert result.stdout == ""
    assert str(slos) in result.stderr and "Traceback" not in result.stderr


@pytest.mark.covers("13.1:verify")
def test_missing_sli_directory_has_no_error_budget_section(tmp_path):
    result = _run(sli=tmp_path / "none")
    assert result.returncode == 0, result.stderr
    assert "Error budget" not in result.stdout and "##" not in result.stdout
