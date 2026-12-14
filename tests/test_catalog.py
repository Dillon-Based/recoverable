"""Parsing the Catalog: field-specific errors, the model it builds, and the rules the model owns."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from recoverable.adapters.catalog import load_catalog
from recoverable.core.catalog import CatalogInvalid, parse_catalog
from recoverable.core.model.catalog import Catalog, CompleteCatalog, MissingDependencies
from recoverable.core.model.graph import Graph
from tests import builders


@pytest.fixture
def catalog():
    return load_catalog(Path("services.yaml"))


def catalog_errors(data: object) -> list[str]:
    """`parse_catalog`'s errors for `data`; none when it parses."""
    try:
        parse_catalog(data)
    except CatalogInvalid as exc:
        return list(exc.errors)
    return []


@pytest.mark.p1
@pytest.mark.covers("1.4:AC-1")
def test_committed_catalog(catalog):
    model = parse_catalog(catalog)
    assert 202 in model.services["make-a-payment"].probe.expect_status
    assert set(model.services["view-balance"].does_not_call) == {"payments-svc"}
    assert not any(service.dependencies for service in model.services.values())


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("probe", None, "probe"),
        ("entry_point", "", "entry_point"),
        ("entry_point", "missing", "entry_point"),
        ("impact_tolerance", {"seconds": 0, "label": "scaled"}, "impact_tolerance.seconds"),
        ("impact_tolerance", {"seconds": True, "label": "scaled"}, "impact_tolerance.seconds"),
        ("dependencies", {"api": {}, "missing": {}}, "dependencies.missing"),
        ("dependencies", {"api": {"critical": False}}, "noncritical_reason"),
        ("dependencies", {"api": {"critical": "false"}}, "critical"),
    ],
)
@pytest.mark.covers("1.4:AC-2")
def test_invalid_service_fields(catalog, field, value, expected):
    catalog = deepcopy(catalog)
    catalog["services"]["make-a-payment"][field] = value
    errors = catalog_errors(catalog)
    assert any("make-a-payment" in error and expected in error for error in errors)


@pytest.mark.p1
def test_noncritical_reason(catalog):
    catalog["services"]["make-a-payment"]["dependencies"] = {
        "redis": {"critical": False, "noncritical_reason": "Fallback available"},
        "postgres": {"critical": True, "noncritical_reason": "Ignored while critical"},
    }
    services = parse_catalog(catalog).services
    assert services["make-a-payment"].noncritical_reasons == {"redis": "Fallback available"}
    assert set(services["make-a-payment"].does_not_call) == set()
    assert set(services["view-balance"].does_not_call) == {"payments-svc"}
    assert services["view-balance"].entry_point == "api"


@pytest.mark.p1
@pytest.mark.parametrize(
    ("opt_out", "component"),
    [
        ({"payments-svc": ""}, "payments-svc"),
        ({"payments-svc": None}, "payments-svc"),
        ({"missing": "Not used"}, "missing"),
        ({"api": "Not used"}, "api"),
        ({"redis": "Not used"}, "redis"),
    ],
    ids=["empty-reason", "no-reason", "unknown", "entry-point", "also-a-dependency"],
)
def test_invalid_does_not_call(catalog, opt_out, component):
    service = catalog["services"]["view-balance"]
    service["does_not_call"] = opt_out
    service["dependencies"] = {"redis": {}}
    errors = catalog_errors(catalog)
    assert [error.split(": ")[0] for error in errors] == [f"services.view-balance.does_not_call.{component}"]


@pytest.mark.p1
@pytest.mark.parametrize("field", ["does_not_call", "dependencies"])
@pytest.mark.parametrize("value", [None, [], "payments-svc"])
def test_optional_maps_must_be_mappings(catalog, field, value):
    catalog["services"]["view-balance"][field] = value
    assert catalog_errors(catalog) == [f"services.view-balance.{field}: must be a mapping"]


NOT_A_MAPPING = "catalog: must be a mapping"
NO_COMPONENTS = "components: must be a non-empty list"
NO_SERVICES = "services: must be a non-empty mapping"


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (None, [NOT_A_MAPPING, NO_COMPONENTS, NO_SERVICES]),
        ([], [NOT_A_MAPPING, NO_COMPONENTS, NO_SERVICES]),
        ({}, [NO_COMPONENTS, NO_SERVICES]),
        ({"components": [], "services": []}, [NO_COMPONENTS, NO_SERVICES]),
    ],
)
def test_invalid_root(data, expected):
    assert catalog_errors(data) == expected


@pytest.mark.p1
def test_the_policy_view_is_the_catalog_as_written(catalog):
    """The Policies read the Catalog as `services.yaml` wrote it: 50 stays 50 and absent fields stay absent."""
    del catalog["services"]["view-balance"]["probe"]
    assert parse_catalog(catalog, complete=False).policy_view() == catalog


@pytest.mark.p1
def test_business_services_iterate_in_id_order(catalog):
    catalog["services"] = dict(reversed(catalog["services"].items()))
    assert list(parse_catalog(catalog).services) == ["make-a-payment", "view-balance"]


@pytest.mark.p1
@pytest.mark.parametrize("field", ["probe", "impact_tolerance"])
def test_only_an_incomplete_catalog_may_lack_a_probe_or_impact_tolerance(catalog, field):
    del catalog["services"]["view-balance"][field]
    with pytest.raises(CatalogInvalid, match=rf"services\.view-balance\.{field}"):
        parse_catalog(catalog)
    incomplete = parse_catalog(catalog, complete=False)
    assert type(incomplete) is Catalog
    assert getattr(incomplete.services["view-balance"], field) is None


@pytest.mark.p1
def test_an_incomplete_catalog_still_refuses_an_invalid_probe(catalog):
    catalog["services"]["view-balance"]["probe"]["method"] = "PUT"
    with pytest.raises(CatalogInvalid, match=r"probe\.method"):
        parse_catalog(catalog, complete=False)


def _graph_with_dependencies_for(*services: str) -> Graph:
    return Graph.model_validate_json(
        json.dumps(
            {
                "schema_version": 1,
                "basis": "state",
                "as_of": "2026-12-07T12:00:00Z",
                "components": [builders.component("api", entry_point=True)],
                "edges": [],
                "dependencies": [builders.dependency(service, "api") for service in services],
                "unmanaged_resources": [],
                "unmapped_peers": [],
            }
        )
    )


@pytest.mark.p1
def test_a_business_service_the_graph_predates_is_refused():
    catalog = builders.catalog()
    assert isinstance(catalog, CompleteCatalog)
    catalog.require_dependencies(_graph_with_dependencies_for("make-a-payment", "view-balance"))
    with pytest.raises(
        MissingDependencies, match="'view-balance' has no Dependencies in the graph; it predates the catalog"
    ):
        catalog.require_dependencies(_graph_with_dependencies_for("make-a-payment"))
