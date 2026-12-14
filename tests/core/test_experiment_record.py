"""Parsing Experiment Records and their Probe timelines (AD-6)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from recoverable.core.evidence import parse_record

pytestmark = pytest.mark.p0

BODY = ("body",)
RESULT = ("body", "results", 0)
OBSERVATION = ("body", "probe_timelines", "make-a-payment", 0)

BODY_FIELDS = (
    "target_component",
    "fault_type",
    "mechanism",
    "started_at",
    "ended_at",
    "aborted",
    "results",
    "probe_timelines",
)
RESULT_FIELDS = (
    "business_service",
    "component",
    "disruption_duration_s",
    "impact_tolerance_s",
    "aborted",
    "passed",
)
OBSERVATION_FIELDS = ("offset_s", "ok", "status")


@pytest.fixture
def document(repo_root: Path) -> dict:
    [path] = (repo_root / "tests/fixtures/experiment").rglob("*.jsonl")
    return json.loads(path.read_bytes())


def _at(document: dict, path: tuple) -> dict:
    for key in path:
        document = document[key]
    return document


def _parse(document: dict):
    return parse_record(json.dumps(document).encode())


def _refusals(document: dict) -> dict[str, str]:
    """Error message by dotted field location."""
    with pytest.raises(ValidationError) as refused:
        _parse(document)
    return {".".join(map(str, e["loc"])): e["msg"] for e in refused.value.errors()}


def _location(path: tuple, field: str) -> str:
    return ".".join(map(str, ("experiment", *path, field)))


@pytest.mark.parametrize(
    ("path", "field"),
    [(BODY, field) for field in BODY_FIELDS]
    + [(RESULT, field) for field in RESULT_FIELDS]
    + [(OBSERVATION, field) for field in OBSERVATION_FIELDS],
)
def test_missing_field_is_refused(document, path, field):
    del _at(document, path)[field]

    assert list(_refusals(document)) == [_location(path, field)]


@pytest.mark.parametrize("path", [BODY, RESULT, OBSERVATION])
def test_unknown_field_is_refused(document, path):
    _at(document, path)["extra"] = "x"

    assert list(_refusals(document)) == [_location(path, "extra")]


@pytest.mark.parametrize(
    ("path", "field", "value"),
    [
        (BODY, "target_component", "Postgres"),
        (BODY, "target_component", "postgres\n"),
        (BODY, "fault_type", ""),
        (BODY, "mechanism", ""),
        (BODY, "started_at", "2026-12-07T13:59:00+02:00"),
        (BODY, "ended_at", "1780000000"),
        (BODY, "aborted", 0),
        (BODY, "results", {}),
        (BODY, "probe_timelines", []),
        (RESULT, "business_service", "make_a_payment"),
        (RESULT, "component", "-postgres"),
        (RESULT, "disruption_duration_s", -0.1),
        (RESULT, "disruption_duration_s", float("inf")),
        (RESULT, "disruption_duration_s", "2.0"),
        (RESULT, "impact_tolerance_s", 0),
        (RESULT, "impact_tolerance_s", float("nan")),
        (RESULT, "aborted", "false"),
        (RESULT, "passed", 1),
        (OBSERVATION, "offset_s", -1),
        (OBSERVATION, "offset_s", float("inf")),
        (OBSERVATION, "offset_s", True),
        (OBSERVATION, "ok", "true"),
        (OBSERVATION, "status", 99),
        (OBSERVATION, "status", 600),
        (OBSERVATION, "status", "201"),
    ],
)
def test_bad_value_is_refused(document, path, field, value):
    _at(document, path)[field] = value

    assert list(_refusals(document)) == [_location(path, field)]


@pytest.mark.parametrize(
    ("path", "field", "value"),
    [
        (RESULT, "disruption_duration_s", 0),
        (OBSERVATION, "status", 100),
        (OBSERVATION, "status", 599),
        (OBSERVATION, "status", None),
    ],
)
def test_boundary_value_is_accepted(document, path, field, value):
    _at(document, path)[field] = value

    parsed = _parse(document).model_dump(mode="json")

    assert _at(parsed, path)[field] == value


@pytest.mark.covers("2.2:AC-2")
def test_aborted_result_cannot_pass(document):
    _at(document, RESULT).update(aborted=True, passed=True)

    assert list(_refusals(document)) == [_location(RESULT, "passed")]


def test_aborted_and_failed_result_is_accepted(document):
    _at(document, RESULT).update(aborted=True, passed=False)

    result = _parse(document).body.results[0]

    assert (result.aborted, result.passed) == (True, False)


@pytest.mark.covers("2.2:AC-2")
def test_result_without_a_timeline_is_refused(document):
    del document["body"]["probe_timelines"]["view-balance"]

    refusals = _refusals(document)

    assert list(refusals) == [_location(BODY, "probe_timelines")]
    assert "view-balance" in refusals[_location(BODY, "probe_timelines")]


def test_empty_timeline_is_refused(document):
    document["body"]["probe_timelines"]["view-balance"] = []

    assert list(_refusals(document)) == [_location(BODY, "probe_timelines.view-balance")]


def test_timeline_key_must_be_a_business_service_id(document):
    timelines = document["body"]["probe_timelines"]
    timelines["View Balance"] = timelines["view-balance"]

    [location] = _refusals(document)

    assert location.startswith(_location(BODY, "probe_timelines.View Balance"))


def test_unknown_kind_is_refused(document):
    document["kind"] = "runbook"

    [message] = _refusals(document).values()

    assert "'kind'" in message


def test_parsed_record_is_frozen(document):
    record = _parse(document)

    with pytest.raises(ValueError, match="frozen"):
        record.body.results[0].passed = False
