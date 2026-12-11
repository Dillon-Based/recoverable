import datetime
from pathlib import Path

import pytest

from recoverable.core.model.slo import SliPoint, SloDefinition
from recoverable.core.slo import evaluate, parse_points, points_to_bytes, sli_point_schema

pytestmark = pytest.mark.p1

FIXTURES = Path(__file__).parent.parent / "fixtures" / "slo"
AS_OF = datetime.datetime(2026, 12, 11, 9, 30, tzinfo=datetime.UTC)
LATENCY = SloDefinition(id="check-latency", name="check-latency", sli="check-latency", target=0.95, window_days=28, threshold_seconds=120)
SUCCESS = SloDefinition(id="check-success", name="check-success", sli="check-success", target=0.99, window_days=28)
FRESH = SloDefinition(id="evidence-freshness", name="evidence-freshness", sli="evidence-freshness", target=0.95, window_days=28)


def point(day, good=True, seeded=False, sli="check-latency", run_id=1):
    return SliPoint(
        schema_version=1, sli=sli, day=day, run_id=run_id, value=1.0,
        good=good, as_of=AS_OF, seeded=seeded,
    )


def fixture(name):
    return parse_points((FIXTURES / f"{name}.jsonl").read_bytes())


def test_latency_in_window_matches_hand_computed_values():
    (status,) = evaluate([LATENCY], fixture("check-latency"), AS_OF)
    assert (status.events, status.bad_seen, status.bad_allowed) == (100, 4, 5.0)
    assert status.attainment == 0.96
    assert status.remaining_budget == 0.2
    assert status.seeded is False


def test_success_matches_hand_computed_values():
    (status,) = evaluate([SUCCESS], fixture("check-success"), AS_OF)
    assert (status.events, status.bad_seen, status.bad_allowed) == (200, 1, 2.0)
    assert status.attainment == 0.995
    assert status.remaining_budget == 0.5


def test_freshness_exhausted_budget_is_zero_not_negative():
    (status,) = evaluate([FRESH], fixture("evidence-freshness"), AS_OF)
    assert (status.events, status.bad_seen, status.bad_allowed) == (20, 2, 1.0)
    assert status.attainment == 0.9
    assert status.remaining_budget == 0.0


def test_all_three_slos_evaluate_together_from_one_point_set():
    points = [*fixture("check-latency"), *fixture("check-success"), *fixture("evidence-freshness")]
    statuses = evaluate([LATENCY, SUCCESS, FRESH], points, AS_OF)
    assert [s.events for s in statuses] == [100, 200, 20]


def test_window_edge_28_days_counts_and_29_days_does_not():
    today = AS_OF.date()
    points = [
        point(today - datetime.timedelta(days=28), run_id=1),
        point(today - datetime.timedelta(days=29), good=False, run_id=2),
        point(today + datetime.timedelta(days=1), good=False, run_id=3),
    ]
    (status,) = evaluate([LATENCY], points, AS_OF)
    assert (status.events, status.bad_seen) == (1, 0)


def test_seeded_flag_follows_points_in_the_window_only():
    today = AS_OF.date()
    old_seeded = point(today - datetime.timedelta(days=40), seeded=True)
    assert evaluate([LATENCY], [point(today), old_seeded], AS_OF)[0].seeded is False
    assert evaluate([LATENCY], [point(today), point(today, seeded=True, run_id=2)], AS_OF)[0].seeded is True


def test_no_events_has_null_attainment_and_full_budget():
    (status,) = evaluate([LATENCY], [], AS_OF)
    assert (status.events, status.attainment, status.remaining_budget, status.seeded) == (0, None, 1.0, False)


def test_other_slis_do_not_leak_into_a_status():
    (status,) = evaluate([LATENCY], [point(AS_OF.date(), sli="check-success")], AS_OF)
    assert status.events == 0


def test_target_of_one_allows_no_bad_events():
    perfect = SloDefinition(id="check-latency", name="check-latency", sli="check-latency", target=1, window_days=28)
    day = AS_OF.date()
    assert evaluate([perfect], [point(day)], AS_OF)[0].remaining_budget == 1.0
    assert evaluate([perfect], [point(day, good=False)], AS_OF)[0].remaining_budget == 0.0


def test_canonical_jsonl_round_trips_and_orders_points():
    points = fixture("check-latency")
    data = points_to_bytes(reversed(points))
    assert data == (FIXTURES / "check-latency.jsonl").read_bytes()
    assert data.endswith(b"\n") and data.count(b"\n") == len(points)
    assert points_to_bytes(parse_points(data)) == data


@pytest.mark.p2
def test_point_schema_forbids_extra_fields():
    assert sli_point_schema()["additionalProperties"] is False


def test_reversed_input_gives_the_same_bytes_even_with_null_run_ids():
    day = AS_OF.date()
    points = [point(day, run_id=None, good=g) for g in (True, False)] + [point(day, run_id=-1)]
    assert points_to_bytes(points) == points_to_bytes(reversed(points))


def test_window_uses_the_utc_day_of_a_non_utc_as_of():
    # 2026-12-11 23:30 at UTC-5 is 2026-12-12 04:30 UTC, so day 12-12 is today and 11-14 is the edge.
    local = datetime.datetime(2026, 12, 11, 23, 30, tzinfo=datetime.timezone(datetime.timedelta(hours=-5)))
    points = [point(datetime.date(2026, 12, 12), run_id=1), point(datetime.date(2026, 11, 14), run_id=2),
              point(datetime.date(2026, 11, 13), run_id=3)]
    assert evaluate([LATENCY], points, local)[0].events == 2


def test_malformed_point_is_reported_with_its_line_number():
    good = points_to_bytes([point(AS_OF.date())]).decode()
    with pytest.raises(ValueError, match="^line 2: "):
        parse_points((good + "{bad\n").encode())
