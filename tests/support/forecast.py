"""Forecast fixtures the core tests share: the Catalog, records, cost model and planned changes behind a Forecast.

`forecast` calls `core.forecast` directly over a policy input; `assess_forecast` runs `core.check.assess` with the
tier result faked, so a test sees the Forecast in the comment.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from recoverable.adapters.ledger_store import load_records
from recoverable.core.catalog import parse_catalog
from recoverable.core.check import Assessment, assess
from recoverable.core.forecast import forecast as build_forecast
from recoverable.core.model.forecast import CostModel, Forecast
from recoverable.core.model.graph import Graph
from recoverable.core.policy_input import TierResult
from recoverable.core.policy_input import build as build_policy_input
from tests.builders import config_svc_graph, graph
from tests.conftest import FIXED_AS_OF
from tests.fakes import FakePolicyEvaluator
from tests.support import plans

ROOT = Path(__file__).resolve().parents[2]
CATALOG = parse_catalog(yaml.safe_load((ROOT / "tests/fixtures/services-180.yaml").read_text(encoding="utf-8")))
TEMPLATES = {
    str(path.relative_to(ROOT / "templates/runbook")): path.read_text(encoding="utf-8")
    for path in sorted((ROOT / "templates/runbook").rglob("*.j2"))
}
FULL = tuple(load_records(ROOT / "tests/fixtures/ledgers/full-coverage-one-failed"))
ABORTED = tuple(load_records(ROOT / "tests/fixtures/ledgers/one-aborted-result"))
TIER = TierResult("1.0.0", "high", ())
# Distinct values, so a figure taken from the wrong key cannot pass.
COST_MODEL_DOC: dict[str, Any] = {
    "version": 1,
    "statement": "invented for a synthetic estate",
    "durations": {
        "alerting_delay_s": {"low": 20, "high": 90, "label": "assumed"},
        "manual_rollback_s": {"low": 100, "high": 400, "label": "assumed"},
        "fix_forward_multiplier": {"low": 2, "high": 5, "label": "assumed"},
        "unmeasured_default_s": {"low": 45, "high": 700, "label": "unmeasured"},
    },
}
COST_MODEL = CostModel.model_validate(COST_MODEL_DOC)
TOLERANCES = {service_id: float(s.impact_tolerance.seconds) for service_id, s in CATALOG.services.items()}

BASE = graph()
MIXED_HEAD = config_svc_graph("make-a-payment", "view-balance")
MIXED = ("postgres", "redis", "card-network", "config-svc")  # aborted, measured, measured (190 s), Untested
MIXED_RECORDS = (*FULL, *ABORTED)


def planned(*components: str) -> tuple[dict, dict]:
    """Base and head planned values in which each of `components` changes: an update, or a create for config-svc."""
    base, head = {}, {}
    for name in components:
        address = f"aws_ecs_service.{name.replace('-', '_')}"
        if name != "config-svc":
            base[address] = plans.planned_value(address, name, desired_count=1)
        head[address] = plans.planned_value(address, name, desired_count=2)
    return base, head


def forecast_input(*components: str, records=FULL, head: Graph = BASE, as_of: datetime = FIXED_AS_OF) -> dict:
    """The policy input of a change to `components`, with no tier data."""
    base_planned, head_planned = planned(*components)
    return build_policy_input(
        BASE, head, CATALOG, as_of, records, base_planned=base_planned, head_planned=head_planned, tier_data=None
    )


def forecast(
    *components: str, records=FULL, head: Graph = BASE, cost_model=COST_MODEL, as_of=FIXED_AS_OF, tolerances=TOLERANCES
) -> Forecast:
    """The Forecast of a change to `components` at tier High with no signals."""
    policy_input = forecast_input(*components, records=records, head=head, as_of=as_of)
    result = build_forecast(
        policy_input, TIER, records=records, cost_model=cost_model, as_of=as_of, base_tolerances=tolerances
    )
    assert result is not None
    return result


# `assess_forecast`: a postgres replace scored High by a faked tier result (story 14.1).

TIER_DATA = plans.tier_data(force_replace=("db_name",))
PG_BASE = {"aws_db_instance.postgres": plans.planned_value("aws_db_instance.postgres", "postgres", db_name="a")}
PG_HEAD = {"aws_db_instance.postgres": plans.planned_value("aws_db_instance.postgres", "postgres", db_name="b")}
HIGH = TierResult(
    "1.0.0",
    "high",
    ({"id": "stateful-replace", "message": "replace of stateful aws_db_instance.postgres on Component postgres"},),
)


def assess_forecast(
    head: Graph = BASE, tiers=(HIGH,), tier_data=TIER_DATA, planned=(PG_BASE, PG_HEAD), **kwargs
) -> Assessment:
    """`core.check.assess` from the fixture graph to `head`, with `tiers` as the faked tier results."""
    evaluate = FakePolicyEvaluator(*kwargs.pop("findings", ()), tiers=tiers)
    return assess(
        BASE,
        head,
        CATALOG,
        evaluate,
        as_of=FIXED_AS_OF,
        templates=TEMPLATES,
        records=kwargs.pop("records", FULL),
        base_planned=planned[0],
        head_planned=planned[1],
        tier_data=tier_data,
        **kwargs,
    )
