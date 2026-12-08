"""The Discovery wiring: the only module that reads Terraform and traces (AD-2, AD-8)."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NoReturn

import yaml

from recoverable.adapters.catalog import load_catalog
from recoverable.adapters.otel_s3 import read_traces
from recoverable.adapters.terraform import PEER_OUTPUT, read_plan
from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.catalog import business_services, validate_catalog
from recoverable.core.graph import (
    EntryPointNotFound,
    NoPeerTable,
    NoSpansInWindow,
    build,
    concentration_risks,
    observe,
)
from recoverable.core.model.graph import Graph, Observed

GRAPH = Path("state/graph.json")
OBSERVED = Path("state/observed.json")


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
    if errors:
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
) -> None:
    """Write the graph of the plan, with Observed edges from `traces` or `observed_file` if given.

    Only `traces` also writes `observed.json`. Nothing is written unless every input is usable.
    """
    # The run's start time (AD-5), taken before any input is read.
    as_of = as_of or datetime.now(UTC).replace(microsecond=0)
    services = business_services(valid_catalog(catalog))
    try:
        snapshot = read_plan(plan)
    except (OSError, ValueError) as exc:
        _fail(plan, exc)

    observed = None
    if traces is not None:
        window = timedelta(minutes=window_minutes)
        try:
            observed = observe(read_traces(traces, as_of - window), snapshot, as_of, window)
        except NoPeerTable:
            _fail(plan, f"output {PEER_OUTPUT} is absent or unknown, and --traces needs it")
        except NoSpansInWindow:
            _fail(traces, f"no calls (CLIENT spans) start in the {window_minutes} minutes before {as_of:%Y-%m-%dT%H:%M:%SZ}")
        except (OSError, ValueError) as exc:
            _fail(traces, exc)
    elif observed_file is not None:
        try:
            observed = Observed.model_validate_json(observed_file.read_bytes())
        except (OSError, ValueError) as exc:
            _fail(observed_file, exc)

    try:
        graph = build(snapshot, "plan", as_of, services, observed)
    except EntryPointNotFound as exc:
        _fail(catalog, exc)
    except ValueError as exc:
        _fail(plan, exc)

    if traces is not None:
        _write(OBSERVED, observed)
    _write(GRAPH, graph)
    hidden = [f"{edge.source} -> {edge.target}" for edge in graph.edges if edge.hidden_coupling]
    unmapped = [f"{peer.source} -> {peer.peer}" for peer in graph.unmapped_peers]
    print(
        f"{GRAPH}: {len(graph.components)} Components, {len(graph.edges)} edges, "
        f"{len(graph.dependencies)} Dependencies, "
        f"Concentration Risks: {', '.join(concentration_risks(graph)) or 'none'}; "
        f"hidden couplings: {', '.join(hidden) or 'none'}; "
        f"unmapped peers: {', '.join(unmapped) or 'none'}"
    )


def _write(path: Path, document: Graph | Observed) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(canonical_json_bytes(document.model_dump(mode="json", by_alias=True)))
    except OSError as exc:
        _fail(path, exc)
