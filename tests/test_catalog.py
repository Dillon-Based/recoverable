"""Catalog schema and semantic validation."""
from copy import deepcopy
from pathlib import Path

import pytest

from recoverable.adapters.catalog import load_catalog
from recoverable.core.catalog import validate_catalog


@pytest.fixture
def catalog():
    return load_catalog(Path("services.yaml"))


def test_committed_catalog(catalog):
    assert validate_catalog(catalog) == []
    assert 202 in catalog["services"]["make-a-payment"]["probe"]["expect_status"]
    assert set(catalog["services"]["view-balance"]["dependencies"]) == {"api", "ledger-svc", "postgres"}


@pytest.mark.parametrize("field,value,expected", [
    ("probe", None, "probe"),
    ("entry_point", "", "entry_point"),
    ("entry_point", "missing", "entry_point"),
    ("impact_tolerance", {"seconds": 0, "label": "scaled"}, "impact_tolerance.seconds"),
    ("impact_tolerance", {"seconds": True, "label": "scaled"}, "impact_tolerance.seconds"),
    ("dependencies", {"api": {}, "missing": {}}, "dependencies.missing"),
    ("dependencies", {"api": {"critical": False}}, "noncritical_reason"),
    ("dependencies", {"api": {"critical": "false"}}, "critical"),
])
def test_invalid_service_fields(catalog, field, value, expected):
    catalog = deepcopy(catalog)
    catalog["services"]["make-a-payment"][field] = value
    errors = validate_catalog(catalog)
    assert any("make-a-payment" in error and expected in error for error in errors)


def test_noncritical_reason(catalog):
    catalog["services"]["make-a-payment"]["dependencies"]["redis"] = {
        "critical": False, "noncritical_reason": "Fallback available"
    }
    assert validate_catalog(catalog) == []


@pytest.mark.parametrize("data", [None, [], {}, {"components": [], "services": []}])
def test_invalid_root(data):
    assert validate_catalog(data)
