import datetime
from pathlib import Path

import pytest

from recoverable.adapters.ledger_store import load_records
from recoverable.core.model.graph import Graph
from recoverable.core.slo import day_end, freshness_point
from recoverable.core.status import dependency_statuses

pytestmark = pytest.mark.p1

ROOT = Path(__file__).resolve().parents[2]
GRAPH = Graph.model_validate_json((ROOT / "tests/fixtures/graph/graph.json").read_text())
# The newest record of the Components it covers was recorded at 2026-08-09T12:00Z.
RECORDS = load_records(ROOT / "tests/fixtures/ledgers/records-120-days-old")


def point(day: datetime.date):
    return freshness_point(dependency_statuses(GRAPH, RECORDS, as_of=day_end(day)), day)


def test_a_record_89_days_old_at_the_days_end_is_good():
    p = point(datetime.date(2026, 11, 6))  # 89 days 12 h after the record
    assert (p.good, p.value, p.sli, p.run_id) == (True, 0.0, "evidence-freshness", None)


def test_a_record_91_days_old_at_the_days_end_is_bad():
    p = point(datetime.date(2026, 11, 8))  # 91 days 12 h after the record
    assert p.good is False and p.value > 0


def test_the_points_as_of_is_the_days_end_not_the_run_time():
    p = point(datetime.date(2026, 11, 6))
    assert p.as_of == datetime.datetime(2026, 11, 6, 23, 59, 59, 999999, tzinfo=datetime.UTC)
    assert p.day == datetime.date(2026, 11, 6) and p.seeded is False


def test_untested_dependencies_are_not_stale():
    p = freshness_point(
        dependency_statuses(GRAPH, [], as_of=day_end(datetime.date(2026, 12, 10))), datetime.date(2026, 12, 10)
    )
    assert p.good is True and p.value == 0
