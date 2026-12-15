"""The v1 Change Forecast Record preserves the Forecast and its merge-time inputs."""

import json
from datetime import datetime

import jsonschema
import pytest

from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.evidence import build_forecast_record, parse_record, record_schema
from recoverable.core.model.forecast import Forecast
from recoverable.core.model.record import ForecastRecord
from tests.builders import forecast_file

pytestmark = [pytest.mark.p1, pytest.mark.covers("15.1:verify")]

FIELDS = ("pr", "base_commit", "merge_commit", "checked_head", "as_of", "labels", "input_versions", "forecast")


@pytest.fixture
def document(repo_root):
    return json.loads(forecast_file(repo_root).read_bytes())


def _build(document, repo_map):
    body = document["body"]
    assert set(body) == set(FIELDS)
    forecast = Forecast.model_validate_json(json.dumps(body["forecast"]))
    assert forecast.cost is not None
    return build_forecast_record(
        **{key: body[key] for key in FIELDS if key not in ("as_of", "forecast")},
        as_of=datetime.fromisoformat(body["as_of"]),
        forecast=forecast,
        record_id=document["record_id"],
        run_id=document["run_id"],
        recorded_at=datetime.fromisoformat(document["recorded_at"]),
        control_map=repo_map,
    )


def test_builder_rejects_a_bare_label_string(document, repo_map):
    document["body"]["labels"] = "canary"
    with pytest.raises(ValueError, match="labels"):
        _build(document, repo_map)


def test_priced_forecast_round_trips_with_the_merge_time_and_map_stamp(document, repo_map):
    body = document["body"]
    record = _build(document, repo_map)
    assert record.controls == ("nist-csf-2.0:ID.RA-07",)
    assert record.control_map_version == repo_map.version
    assert record.body.as_of < record.recorded_at
    wire = record.model_dump(mode="json")
    assert wire["body"] == body
    jsonschema.validate(wire, record_schema())
    parsed = parse_record(canonical_json_bytes(wire))
    assert isinstance(parsed, ForecastRecord) and parsed == record
    assert isinstance(parsed.body.forecast, Forecast)
    assert canonical_json_bytes(parsed.body.forecast.model_dump(mode="json")) == canonical_json_bytes(body["forecast"])


def test_no_completed_check_has_a_null_head(document):
    document["body"]["checked_head"] = None
    record = parse_record(canonical_json_bytes(document))
    assert record.body.checked_head is None
    assert record.model_dump(mode="json") == document


@pytest.mark.parametrize("field", FIELDS)
def test_no_field_may_be_omitted(document, field):
    del document["body"][field]
    with pytest.raises(ValueError, match=field):
        parse_record(canonical_json_bytes(document))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("extra", "ignored"),
        ("pr", "42"),
        ("pr", 0),
        ("pr", 2**63),
        ("base_commit", "a" * 39),
        ("merge_commit", "A" * 40),
        ("checked_head", "g" * 40),
        ("checked_head", ""),
        ("input_versions", {"services.yaml": "a" * 41}),
        ("labels", [True]),
        ("forecast", {}),
        ("as_of", "2026-12-06T11:55:00+00:00"),
        ("as_of", "2026-12-06T11:55:00"),
        ("as_of", 123456789),
    ],
)
def test_invalid_body_is_refused(document, field, value):
    document["body"][field] = value
    with pytest.raises(ValueError, match=field):
        parse_record(canonical_json_bytes(document))
