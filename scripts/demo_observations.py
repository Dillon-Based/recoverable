"""Check the evidence produced by the demo before offering a criterion verdict."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from recoverable.core.evidence import parse_record
from recoverable.core.model.graph import Graph
from recoverable.core.model.site_data import SiteData

if TYPE_CHECKING:
    from recoverable.core.model.record import DiscoveryRecord, ExperimentRecord

Verdict = tuple[str, str]
DISCOVERY_GRAPH = "3.4:AC-1"
DISCOVERY_RECORD = "3.4:AC-2"
CALIBRATION = "5.6:verify"
FULL_DEMO = "7.6:verify"
RDS_INSTANCE = "recoverable-postgres"
FAILOVER_COMPLETED = "Multi-AZ instance failover completed"


def _discovery_verdicts(discoveries: list[DiscoveryRecord], expected_graph: str, progress: Path) -> dict[str, Verdict]:
    if not (progress / "discovered").is_file():
        return dict.fromkeys(
            (DISCOVERY_GRAPH, DISCOVERY_RECORD),
            ("blocked", "The live Discovery stage and its ledger guard did not complete."),
        )

    try:
        graph_bytes = Path("state/graph.json").read_bytes()
        graph = Graph.model_validate_json(graph_bytes)
    except (OSError, ValueError):
        return dict.fromkeys(
            (DISCOVERY_GRAPH, DISCOVERY_RECORD),
            ("fail", "Discovery completed but did not produce a valid state graph."),
        )

    record_verdict = ("fail", "Expected one new state Discovery Record stamped ID.AM and bound to this graph.")
    if len(discoveries) == 1:
        discovery = discoveries[0]
        if (
            graph.basis == discovery.body.basis == "state"
            and discovery.body.graph_sha256 == hashlib.sha256(graph_bytes).hexdigest()
            and "nist-csf-2.0:ID.AM" in discovery.controls
        ):
            record_verdict = (
                "pass",
                f"New state Discovery Record {discovery.record_id} has ID.AM and the ledger guard passed.",
            )

    try:
        expected = Graph.model_validate_json(expected_graph)
    except ValueError:
        graph_verdict = ("blocked", "The traced commit has no valid reference graph.")
    else:
        matches = (graph.components, graph.edges, graph.dependencies) == (
            expected.components,
            expected.edges,
            expected.dependencies,
        )
        hidden = any(
            edge.source == "payments-svc" and edge.target == "postgres" and edge.hidden_coupling for edge in graph.edges
        )
        if graph.basis == "state" and matches and hidden:
            graph_verdict = (
                "pass",
                "Live Discovery matched the committed components, edges and dependencies and observed the hidden coupling.",
            )
        else:
            graph_verdict = (
                "fail",
                "The live state graph differed from the committed graph or lacked the hidden coupling.",
            )
    return {DISCOVERY_GRAPH: graph_verdict, DISCOVERY_RECORD: record_verdict}


def _normal_targets() -> set[str]:
    specs = yaml.safe_load(Path("experiments.yaml").read_text())
    return {name for name, spec in specs.items() if "component" not in spec}


def _report_verdict(site: SiteData, redis: ExperimentRecord | None) -> Verdict:
    coverage = site.coverage
    if coverage.total <= 0 or coverage.passing > coverage.total or 5 * coverage.passing < 4 * coverage.total:
        return "fail", "The report did not show at least 80% Coverage."
    if (
        redis is None
        or redis.body.aborted
        or not any(
            result.business_service == "make-a-payment"
            and result.component == "redis"
            and not result.passed
            and not result.aborted
            for result in redis.body.results
        )
    ):
        return "fail", "The new Redis Experiment lacked the make-a-payment Failed Result."

    shown = any(
        dependency.component == "redis"
        and dependency.status == "Failing"
        and dependency.evidence is not None
        and dependency.evidence.record_id == redis.record_id
        for service in site.business_services
        if service.id == "make-a-payment"
        for dependency in service.dependencies
    )
    report = Path("site/report/index.html").read_text()
    redis_row = (
        '<tr data-service="make-a-payment" data-component="redis"><td>redis</td>'
        f'<td data-status="Failing">Failing</td><td>{redis.record_id}</td>'
    )
    expected_coverage = f"{coverage.passing}/{coverage.total}"
    if not shown or redis_row not in report or f'data-coverage="overall">{expected_coverage}</span>' not in report:
        return "fail", "The report did not display the expected Coverage and new Redis Failed Result."
    return "pass", f"Report shows {expected_coverage} Coverage and Redis Failed Result {redis.record_id}."


def _runbooks_show_new_results(site: SiteData, experiments: dict[str, ExperimentRecord]) -> bool:
    graph = Graph.model_validate_json(Path("state/graph.json").read_bytes())
    services = {service.id: service for service in site.business_services}
    for service_id in ("make-a-payment", "view-balance"):
        expected = {dep.component for dep in graph.dependencies if dep.business_service == service_id and dep.critical}
        service = services.get(service_id)
        if not expected or service is None or expected != {dep.component for dep in service.dependencies}:
            return False
        text = Path(f"runbooks/{service_id}.md").read_text()
        critical_section = text.partition("\n## Critical Dependencies\n")[2].partition("\n## ")[0]
        blocks = re.split(r"(?m)^- `([a-z0-9-]+)`\n", critical_section)
        by_component = dict(zip(blocks[1::2], blocks[2::2], strict=True))
        for dependency in service.dependencies:
            record = experiments.get(dependency.component)
            metadata = dependency.evidence
            if record is None or metadata is None or metadata.record_id != record.record_id:
                return False
            latest = next(
                (
                    line
                    for line in by_component.get(dependency.component, "").splitlines()
                    if line.startswith("  - Latest Result: ")
                ),
                "",
            )
            if f"record `{record.record_id}`" not in latest:
                return False
    return True


def _failover_verdict(postgres: ExperimentRecord) -> Verdict:
    # describe-events exposes the documented RDS-EVENT-0049 message rather than an EventID field.
    started, ended = postgres.body.started_at, postgres.body.ended_at
    try:
        result = subprocess.run(
            [
                "aws",
                "rds",
                "describe-events",
                "--region",
                "us-east-1",
                "--source-type",
                "db-instance",
                "--source-identifier",
                RDS_INSTANCE,
                "--event-categories",
                "failover",
                "--start-time",
                started.isoformat(),
                "--end-time",
                ended.isoformat(),
                "--output",
                "json",
                "--no-cli-pager",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        events = json.loads(result.stdout)["Events"]
        for event in events:
            if (
                event.get("SourceIdentifier") == RDS_INSTANCE
                and event.get("SourceType") == "db-instance"
                and "failover" in event.get("EventCategories", [])
                and event.get("Message") == FAILOVER_COMPLETED
            ):
                when = datetime.fromisoformat(event["Date"])
                if when.tzinfo is not None and started <= when <= ended:
                    return (
                        "pass",
                        f"RDS Multi-AZ failover completed at {when.isoformat()} for Experiment {postgres.record_id}.",
                    )
    except (OSError, subprocess.SubprocessError, AttributeError, KeyError, TypeError, ValueError):
        return "blocked", "The RDS failover event lookup could not be verified."
    return "blocked", "RDS reported no completed Multi-AZ failover within the new PostgreSQL Experiment."


def _calibration_verdict(site: SiteData, experiments: dict[str, ExperimentRecord]) -> Verdict:
    failed = [
        (result.business_service, result.component)
        for record in experiments.values()
        for result in record.body.results
        if not result.passed
    ]
    if failed != [("make-a-payment", "redis")] or (site.coverage.passing, site.coverage.total) != (8, 9):
        return "fail", "Expected one Failed Result for make-a-payment with Redis and exactly 8/9 Coverage."
    if any(record.body.aborted for record in experiments.values()) or not _runbooks_show_new_results(site, experiments):
        return "fail", "Both Runbooks must show the new last-tested results for every Critical Dependency."
    postgres = experiments.get("postgres")
    if postgres is None:
        return "blocked", "The demo did not run the PostgreSQL Experiment."
    status, detail = _failover_verdict(postgres)
    return status, f"8/9 Coverage, one Redis Failed Result, and both Runbooks verified. {detail}"


def demo_observations(new_files: list[Path], expected_graph: str, progress: Path, exit_code: int) -> dict[str, Verdict]:
    """Return current demo verdicts. FULL_DEMO is provisional until teardown succeeds."""
    discoveries, experiment_records = [], []
    invalid_records = False
    for path in new_files:
        try:
            record = parse_record(path.read_bytes())
        except (OSError, ValueError):
            invalid_records = True
            continue
        if record.kind == "discovery":
            discoveries.append(record)
        else:
            experiment_records.append(record)

    verdicts = _discovery_verdicts(discoveries, expected_graph, progress)
    if invalid_records and verdicts[DISCOVERY_RECORD][0] == "pass":
        verdicts[DISCOVERY_RECORD] = (
            "blocked",
            "An unreadable new ledger file prevented verifying the Discovery Record count.",
        )
    verdicts[CALIBRATION] = ("blocked", "The complete demo output is required to verify Impact Tolerance calibration.")
    if exit_code:
        verdicts[FULL_DEMO] = ("fail", f"make demo exited {exit_code}.")
        return verdicts

    try:
        normal_targets = _normal_targets()
        actual_targets = Counter(record.body.target_component for record in experiment_records)
        record_ids = {record.record_id for record in [*discoveries, *experiment_records]}
        if (
            invalid_records
            or len(discoveries) != 1
            or len(record_ids) != len(new_files)
            or not normal_targets
            or actual_targets != Counter(normal_targets)
        ):
            verdicts[FULL_DEMO] = (
                "fail",
                "Expected one valid new Discovery Record and one unique Experiment per normal target.",
            )
            return verdicts
        site = SiteData.model_validate_json(Path("site/report/data/site-data.json").read_bytes())
        experiments = {record.body.target_component: record for record in experiment_records}
        status, detail = _report_verdict(site, experiments.get("redis"))
        verdicts[FULL_DEMO] = (
            status,
            f"Discovery {discoveries[0].record_id}; {len(experiments)} new Experiments. {detail}",
        )
    except (OSError, ValueError, AttributeError, TypeError, yaml.YAMLError):
        verdicts[FULL_DEMO] = ("fail", "Could not verify the demo's Experiment targets or report artifacts.")
        return verdicts

    if status == "pass":
        try:
            verdicts[CALIBRATION] = _calibration_verdict(site, experiments)
        except (OSError, ValueError):
            verdicts[CALIBRATION] = ("fail", "Could not verify the new last-tested results in both Runbooks.")
    return verdicts
