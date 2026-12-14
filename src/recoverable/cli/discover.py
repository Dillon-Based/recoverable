"""The Discovery wiring: the only module that reads Terraform and traces (AD-2, AD-8)."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NoReturn

import yaml

from recoverable.adapters.catalog import load_catalog
from recoverable.adapters.control_map import load_control_map
from recoverable.adapters.exclusions import ExclusionError, load_exclusions
from recoverable.adapters.ledger_store import mint_ulid, write_record
from recoverable.adapters.otel_s3 import read_traces
from recoverable.adapters.resource_explorer import ResourceExplorerError, list_live, read_listing, resource_exists
from recoverable.adapters.terraform import PEER_OUTPUT, TerraformStateError, read_plan, read_state
from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.catalog import business_services, validate_catalog
from recoverable.core.evidence import build_discovery_record
from recoverable.core.graph import (
    EntryPointNotFound,
    IdleEntryPoint,
    NoPeerTable,
    NoSpansInWindow,
    build,
    concentration_risks,
    observe,
)
from recoverable.core.model.graph import Graph, Observed
from recoverable.core.unmanaged import find_unmanaged

GRAPH = Path("state/graph.json")
OBSERVED = Path("state/observed.json")
LEDGER = Path("evidence/ledger")
EXCLUSIONS = Path("unmanaged-exclusions.yaml")


def _fail(source: object, problem: object) -> NoReturn:
    print(f"{source}: {problem}", file=sys.stderr)
    raise SystemExit(1)


def valid_catalog(path: Path) -> dict:
    """The parsed catalog at `path`; otherwise say why on stderr and exit 1."""
    try:
        data = load_catalog(path)
    except (OSError, UnicodeError, ValueError, yaml.YAMLError) as exc:
        _fail(path, exc)
    errors = validate_catalog(data)
    if errors or not isinstance(data, dict):  # every non-mapping has an error
        for error in errors:
            print(f"{path}: {error}", file=sys.stderr)
        raise SystemExit(1)
    return data


def discover(
    plan: Path,
    catalog: Path,
    as_of: datetime | None,
    traces: str | None,
    observed_file: Path | None,
    window_minutes: int,
    state: Path | None = None,
    controls: Path = Path("controls"),
    exclusions: Path = EXCLUSIONS,
    resources: Path | None = None,
) -> None:
    """Write the graph of the plan, with Observed edges from `traces` or `observed_file` if given.

    With `state` the graph is of the deployed estate, lists its Unmanaged Resources from Resource Explorer
    (or from the saved listing `resources`, less the lines of `exclusions`), and appends one Discovery Record.
    Only `traces` also writes `observed.json`. Nothing is written unless every input is usable.
    """
    # The run's start time (AD-5), taken before any input is read.
    as_of = as_of or datetime.now(UTC).replace(microsecond=0)
    services = business_services(valid_catalog(catalog))
    try:
        snapshot = read_plan(plan) if state is None else read_state(state, plan)
    except TerraformStateError as exc:
        _fail(state, exc)
    except OSError as exc:
        _fail(exc.filename or plan, exc)
    except ValueError as exc:
        _fail(plan, exc)
    source = state or plan  # where the Components and the peer table came from

    observed = traced = None
    if traces is not None:
        window = timedelta(minutes=window_minutes)
        try:
            observed = traced = observe(
                read_traces(traces, as_of - window),
                snapshot,
                as_of,
                window,
                entry_points={service.entry_point for service in services},
            )
        except NoPeerTable:
            _fail(source, f"output {PEER_OUTPUT} is absent or unknown, and --traces needs it")
        except NoSpansInWindow:
            _fail(
                traces,
                f"no calls (CLIENT spans) start in the {window_minutes} minutes before {as_of:%Y-%m-%dT%H:%M:%SZ}",
            )
        except IdleEntryPoint as exc:
            _fail(
                traces,
                f"no calls from entry point {exc} start in the {window_minutes} minutes before "
                f"{as_of:%Y-%m-%dT%H:%M:%SZ}; probe the estate first",
            )
        except (OSError, ValueError) as exc:
            _fail(traces, exc)
    elif observed_file is not None:
        try:
            observed = Observed.model_validate_json(observed_file.read_bytes())
        except (OSError, ValueError) as exc:
            _fail(observed_file, exc)

    unmanaged = ()
    if state is not None:
        try:
            rules = load_exclusions(exclusions)
        except OSError as exc:
            _fail(exc.filename or exclusions, exc)
        except ExclusionError as exc:
            _fail(exclusions, exc)
        try:
            live = list_live() if resources is None else read_listing(resources)
            clients: dict = {}
            # A saved listing is offline; only the live index can name a resource that was deleted.
            exists = (lambda item: resource_exists(item, clients)) if resources is None else (lambda _: True)
            unmanaged = find_unmanaged(live, snapshot.managed_arns, snapshot.managed_ids, rules, exists)
        except OSError as exc:
            _fail(exc.filename or resources, exc)
        except ResourceExplorerError as exc:
            _fail(resources or "Resource Explorer", exc)

    try:
        graph = build(snapshot, "plan" if state is None else "state", as_of, services, observed, unmanaged)
    except EntryPointNotFound as exc:
        _fail(catalog, exc)
    except ValueError as exc:
        _fail(source, exc)

    graph_json = _canonical(graph)
    record = None
    if state is not None:
        try:
            record = build_discovery_record(
                graph_json,
                record_id=mint_ulid(),
                run_id=mint_ulid(),
                as_of=graph.as_of,
                control_map=load_control_map(controls),
            )
        except (OSError, ValueError) as exc:
            _fail(controls, exc)

    if traced is not None:
        _write(OBSERVED, _canonical(traced))
    _write(GRAPH, graph_json)
    if record is not None:
        try:
            written = write_record(LEDGER, record)
        except OSError as exc:
            _fail(LEDGER, exc)
        print(f"{written}: Discovery Record, Controls: {', '.join(record.controls)}")
    hidden = [f"{edge.source} -> {edge.target}" for edge in graph.edges if edge.hidden_coupling]
    unmapped = [f"{peer.source} -> {peer.peer}" for peer in graph.unmapped_peers]
    print(
        f"{GRAPH}: {len(graph.components)} Components, {len(graph.edges)} edges, "
        f"{len(graph.dependencies)} Dependencies, "
        f"Concentration Risks: {', '.join(concentration_risks(graph)) or 'none'}; "
        f"hidden couplings: {', '.join(hidden) or 'none'}; "
        f"unmapped peers: {', '.join(unmapped) or 'none'}; "
        f"Unmanaged Resources: {', '.join(f'{r.type} {r.id}' for r in graph.unmanaged_resources) or 'none'}"
    )


def _canonical(document: Graph | Observed) -> bytes:
    return canonical_json_bytes(document.model_dump(mode="json", by_alias=True))


def _write(path: Path, content: bytes) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    except OSError as exc:
        _fail(path, exc)
