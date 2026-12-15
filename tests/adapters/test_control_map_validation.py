"""The Control Map test: `controls/` is valid, and a bad id never loads (P1-003)."""

from __future__ import annotations

import re
import shutil
from datetime import date, timedelta
from pathlib import Path

import pytest

from recoverable.adapters.control_map import load_control_map
from recoverable.adapters.ledger_store import load_records, write_record
from recoverable.core.evidence import build_discovery_record, build_experiment_record
from recoverable.core.model.control_map import ControlMap
from tests import builders

pytestmark = pytest.mark.p1

EXPERIMENT_CONTROLS = (
    "dora:Art.24",
    "dora:Art.25",
    "nist-csf-2.0:RC.RP",
    "pra-fca:PRA-OR-5.1",
    "pra-fca:SYSC-15A.5.3",
)


@pytest.fixture
def directory(repo_root: Path, tmp_path: Path) -> Path:
    """A copy of `controls/` that a test may change."""
    return Path(shutil.copytree(repo_root / "controls", tmp_path / "controls"))


@pytest.fixture
def build(graph_json, as_of, new_id):
    """A Discovery Record and an Experiment Record against `redis`, from one map."""

    def _build(control_map: ControlMap):
        common = {"as_of": as_of, "control_map": control_map}
        discovery = build_discovery_record(graph_json, record_id=new_id(), run_id=new_id(), **common)
        experiment = build_experiment_record(
            graph_json,
            record_id=new_id(),
            run_id=new_id(),
            target_component="redis",
            fault_type="task-stop",
            mechanism="fis",
            started_at=as_of - timedelta(minutes=5),
            ended_at=as_of - timedelta(minutes=1),
            aborted=False,
            results=[builders.result()],
            probe_timelines={"make-a-payment": builders.probe_timeline("F")},
            **common,
        )
        return discovery, experiment

    return _build


# The committed Control Map in `controls/`: framework id -> number of linked Controls.
REPO_LINKS_BY_FRAMEWORK = {"dora": 3, "nist-csf-2.0": 3, "pra-fca": 6}


def _rewrite(path: Path, pattern: str, replacement: str) -> None:
    """Change the first matching line; fail if none matches."""
    text, count = re.subn(pattern, replacement, path.read_text(encoding="utf-8"), count=1, flags=re.MULTILINE)
    assert count == 1
    path.write_text(text, encoding="utf-8")


def _assert_refused(directory: Path, file: str, named: str) -> None:
    with pytest.raises(ValueError, match=re.escape(named)) as raised:
        load_control_map(directory)

    assert str(directory / file) in str(raised.value)


def test_every_link_in_the_repo_map_is_explained_cited_and_allowlisted(repo_map):
    assert {f.framework_id: len(f.links) for f in repo_map.frameworks} == REPO_LINKS_BY_FRAMEWORK
    for framework in repo_map.frameworks:
        prefix = f"{framework.framework_id}:"
        for control in (*framework.allowlist, *(link.control for link in framework.links)):
            assert control.startswith(prefix) and control.removeprefix(prefix).strip()
        for link in framework.links:
            assert link.control in framework.allowlist
            assert link.rationale.strip() and link.citation.strip()


@pytest.mark.covers("2.6:AC-1")
def test_every_link_in_the_repo_map_is_verified_against_a_dated_source(repo_map):
    links = [link for framework in repo_map.frameworks for link in framework.links]
    assert len(links) == sum(REPO_LINKS_BY_FRAMEWORK.values())
    for link in links:
        assert link.verified_against.source.strip()
        assert isinstance(link.verified_against.date, date)


@pytest.mark.parametrize("file", ["dora.yaml", "nist-csf-2.0.yaml", "pra-fca.yaml"])
@pytest.mark.covers("2.6:AC-1")
def test_link_without_verified_against_is_refused(directory, file):
    _rewrite(directory / file, r"^    verified_against:\n(      .*\n)+", "")

    _assert_refused(directory, file, "links.0.verified_against")


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("source", ""),
        ("source", "      source: ' '\n"),
        ("date", ""),
        ("date", "      date:\n"),
        ("date", "      date: last week\n"),
        ("date", "      date: 20261208\n"),
    ],
    ids=["no-source", "blank-source", "no-date", "empty-date", "words", "number"],
)
@pytest.mark.covers("2.6:AC-1")
def test_link_with_an_incomplete_verified_against_is_refused(directory, field, replacement):
    _rewrite(directory / "dora.yaml", rf"^      {field}: .*\n", replacement)

    _assert_refused(directory, "dora.yaml", f"links.0.verified_against.{field}")


def test_records_built_from_the_repo_map_carry_its_controls(repo_map, build):
    discovery, experiment = build(repo_map)

    assert discovery.controls == builders.REPO_DISCOVERY_CONTROLS
    assert experiment.controls == EXPERIMENT_CONTROLS


@pytest.mark.parametrize("file", ["dora.yaml", "nist-csf-2.0.yaml", "pra-fca.yaml"])
@pytest.mark.parametrize("field", ["rationale", "citation"])
@pytest.mark.parametrize("replacement", ["", "    {field}: ' '\n"], ids=["removed", "blank"])
def test_link_without_a_rationale_or_citation_is_refused(directory, file, field, replacement):
    _rewrite(directory / file, rf"^    {field}: .*\n", replacement.format(field=field))

    # The location, not the bare field: the tmp_path in the message holds "rationale".
    _assert_refused(directory, file, f"links.0.{field}")


@pytest.mark.parametrize(
    "control",
    ["pra-fca:PRA-OR-9.9", "dora:Art.24"],
    ids=["unlisted", "another-framework"],
)
def test_link_outside_its_allowlist_is_refused(directory, control):
    _rewrite(directory / "pra-fca.yaml", r"^    control: .*$", f"    control: {control}")

    _assert_refused(directory, "pra-fca.yaml", repr(control))


@pytest.mark.parametrize(
    "control",
    ["ID.AM", "dora:Art.24", "nist-csf-2.0:", "nist-csf-2.0: "],
    ids=["bare", "other-prefix", "prefix-only", "blank-local-id"],
)
def test_allowlist_entry_that_is_not_qualified_is_refused(directory, control):
    _rewrite(directory / "nist-csf-2.0.yaml", r"^allowlist:$", f"allowlist:\n  - '{control}'")

    _assert_refused(directory, "nist-csf-2.0.yaml", repr(control))


@pytest.mark.covers("2.8:AC-1")
def test_new_framework_is_data_only(directory, repo_root, tmp_path, build):
    shutil.copy(repo_root / "tests/fixtures/controls/fixture-framework.yaml", directory)
    control_map = load_control_map(directory)
    records = build(control_map)
    ledger = tmp_path / "ledger"
    for record in records:
        write_record(ledger, record)

    loaded = {record.kind: record for record in load_records(ledger)}

    assert "fixture-framework:DISCOVERY-1" in loaded["discovery"].controls
    assert "fixture-framework:EXPERIMENT-1" in loaded["experiment"].controls
    assert {record.control_map_version for record in loaded.values()} == {control_map.version}


@pytest.mark.covers("15.1:verify")
def test_forecast_link_is_unconditional_and_cites_risk_assessment(repo_map, directory):
    (link,) = [link for f in repo_map.frameworks for link in f.links if link.record_kind == "forecast"]
    assert link.control == "nist-csf-2.0:ID.RA-07"
    assert link.when is None
    assert "risk" in link.rationale.lower()
    assert "NIST CSWP 29" in link.citation and "Appendix A" in link.citation and "ID.RA-07" in link.citation
    assert "NIST.CSWP.29.pdf" in link.verified_against.source
    assert isinstance(link.verified_against.date, date)

    _rewrite(
        directory / "nist-csf-2.0.yaml",
        "^  - record_kind: forecast$",
        "  - record_kind: forecast\n    when:\n      third_party_target: true",
    )
    _assert_refused(directory, "nist-csf-2.0.yaml", "allowed only on experiment links")
