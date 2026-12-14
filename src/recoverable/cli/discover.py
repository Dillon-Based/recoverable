"""The Discovery wiring: the only module that reads Terraform and traces (AD-2, AD-8)."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import yaml

from recoverable.adapters.catalog import load_catalog
from recoverable.adapters.control_map import load_control_map
from recoverable.adapters.exclusions import ExclusionError, load_exclusions
from recoverable.adapters.ledger_store import mint_ulid, write_record
from recoverable.adapters.otel_s3 import read_traces
from recoverable.adapters.resource_explorer import ResourceExplorerError, list_live, read_listing, resource_exists
from recoverable.adapters.terraform import PEER_OUTPUT, TerraformStateError, read_plan, read_state
from recoverable.cli.errors import CommandFailed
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


def valid_catalog(path: Path) -> dict:
    """The parsed catalog at `path`; otherwise say why on stderr and exit 1."""
    try:
        data = load_catalog(path)
    except (OSError, UnicodeError, ValueError, yaml.YAMLError) as exc:
        raise CommandFailed(path, exc) from exc
    errors = validate_catalog(data)
    if errors or not isinstance(data, dict):  # every non-mapping has an error
        raise CommandFailed(path, *errors or ["not a mapping"])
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
        raise CommandFailed(state, exc) from exc
    except OSError as exc:
        raise CommandFailed(exc.filename or plan, exc) from exc
    except ValueError as exc:
        raise CommandFailed(plan, exc) from exc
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
            raise CommandFailed(source, f"output {PEER_OUTPUT} is absent or unknown, and --traces needs it") from None
        except NoSpansInWindow:
            raise CommandFailed(
                traces,
                f"no calls (CLIENT spans) start in the {window_minutes} minutes before {as_of:%Y-%m-%dT%H:%M:%SZ}",
            ) from None
        except IdleEntryPoint as exc:
            raise CommandFailed(
                traces,
                f"no calls from entry point {exc} start in the {window_minutes} minutes before "
                f"{as_of:%Y-%m-%dT%H:%M:%SZ}; probe the estate first",
            ) from exc
        except (OSError, ValueError) as exc:
            raise CommandFailed(traces, exc) from exc
    elif observed_file is not None:
        try:
            observed = Observed.model_validate_json(observed_file.read_bytes())
        except (OSError, ValueError) as exc:
            raise CommandFailed(observed_file, exc) from exc

    unmanaged = ()
    if state is not None:
        try:
            rules = load_exclusions(exclusions)
        except OSError as exc:
            raise CommandFailed(exc.filename or exclusions, exc) from exc
        except ExclusionError as exc:
            raise CommandFailed(exclusions, exc) from exc
        try:
            live = list_live() if resources is None else read_listing(resources)
            clients: dict = {}
            # A saved listing is offline; only the live index can name a resource that was deleted.
            exists = (lambda item: resource_exists(item, clients)) if resources is None else (lambda _: True)
            unmanaged = find_unmanaged(live, snapshot.managed_arns, snapshot.managed_ids, rules, exists)
        except OSError as exc:
            raise CommandFailed(exc.filename or resources, exc) from exc
        except ResourceExplorerError as exc:
            raise CommandFailed(resources or "Resource Explorer", exc) from exc

    try:
        graph = build(snapshot, "plan" if state is None else "state", as_of, services, observed, unmanaged)
    except EntryPointNotFound as exc:
        raise CommandFailed(catalog, exc) from exc
    except ValueError as exc:
        raise CommandFailed(source, exc) from exc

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
            raise CommandFailed(controls, exc) from exc

    if traced is not None:
        _write(OBSERVED, _canonical(traced))
    _write(GRAPH, graph_json)
    if record is not None:
        try:
            written = write_record(LEDGER, record)
        except OSError as exc:
            raise CommandFailed(LEDGER, exc) from exc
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
        raise CommandFailed(path, exc) from exc
