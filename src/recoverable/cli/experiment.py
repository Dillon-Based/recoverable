"""`recoverable experiment`: run one Experiment on the deployed estate, record it, refresh Runbooks."""

from __future__ import annotations

import argparse
import contextlib
import signal
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import yaml

from recoverable.adapters.catalog import load_catalog
from recoverable.adapters.clock import SystemClock
from recoverable.adapters.estate import AwsTagReader, EstateError, api_origin
from recoverable.adapters.injectors import injector_for
from recoverable.adapters.ledger_store import mint_ulid, write_record
from recoverable.adapters.probes.source import CatalogProbeSource
from recoverable.cli import flags
from recoverable.cli.errors import CommandFailed
from recoverable.cli.inputs import load_inputs
from recoverable.cli.runbooks import runbooks
from recoverable.core.experiment import (
    BaselineNotReached,
    Clock,
    ExperimentRefused,
    parse_experiments,
    run_experiment,
)
from recoverable.core.graph import blast_radius

REGION = "us-east-1"
INTERRUPTED = 130


def aws_clients(region: str = REGION) -> dict[str, Any]:
    """boto3 clients for the Experiment; imported here so other commands do not load the SDK."""
    import boto3

    names = {
        "elbv2": "elbv2",
        "ssm": "ssm",
        "fis": "fis",
        "sts": "sts",
        "tagging": "resourcegroupstaggingapi",
    }
    return {key: boto3.client(service, region_name=region) for key, service in names.items()}


def _sigterm_as_interrupt(signum: int, frame: object) -> None:
    raise KeyboardInterrupt


def experiment(
    component: str,
    variant: str | None = None,
    *,
    experiments: Path = Path("experiments.yaml"),
    catalog: Path = flags.CATALOG,
    graph: Path = flags.GRAPH,
    controls: Path = flags.CONTROLS,
    ledger: Path = flags.LEDGER,
    out: Path = Path("runbooks"),
    templates: Path = flags.RUNBOOK_TEMPLATES,
    clients: Mapping[str, Any] | None = None,
    clock: Clock | None = None,
    probe: Callable[..., tuple[bool, int | None]] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> None:
    """Exits 0 after a recorded Result, Failed or not; 1 on refusal, a missed baseline or an error."""
    name = variant or component
    try:
        specs = parse_experiments(load_catalog(experiments))
    except (OSError, UnicodeError, ValueError, yaml.YAMLError) as exc:
        raise CommandFailed(experiments, exc) from exc
    spec = specs.get(name)
    if spec is None:
        raise CommandFailed(experiments, f"no Experiment named {name!r}")
    if spec.target_component != component:
        raise CommandFailed(experiments, f"{name!r} targets {spec.target_component!r}, not {component!r}")

    inputs = load_inputs(catalog=catalog, graph=graph, controls=controls)
    data, graph_model, graph_json, control_map = inputs.catalog, inputs.graph, inputs.graph_bytes, inputs.control_map
    tolerances = {service_id: float(s.impact_tolerance.seconds) for service_id, s in data.services.items()}
    services = frozenset(blast_radius(graph_model, component))

    clock = clock or SystemClock()
    try:
        clients = clients if clients is not None else aws_clients()
        origin = api_origin(clients["elbv2"])
        tags = AwsTagReader(clients["tagging"], clients["ssm"], clients["fis"], clients["sts"], REGION)
        injector = injector_for(spec, clients, sleep or clock.sleep)
        sources = CatalogProbeSource(origin, data, probe) if probe else CatalogProbeSource(origin, data)
    except (EstateError, ValueError) as exc:
        raise CommandFailed(None, exc) from exc
    except Exception as exc:
        raise CommandFailed(None, f"AWS: {exc}") from exc

    written: list[Path] = []
    previous = None
    with contextlib.suppress(ValueError):  # not the main thread
        previous = signal.signal(signal.SIGTERM, _sigterm_as_interrupt)
    try:
        record = run_experiment(
            spec,
            graph_json,
            tolerances,
            injector,
            sources,
            tags,
            clock,
            control_map,
            run_id=mint_ulid(),
            record_id=mint_ulid(),
            sink=lambda rec: written.append(write_record(ledger, rec)),
        )
    except KeyboardInterrupt:
        print("interrupted: the fault was rolled back and nothing was recorded", file=sys.stderr)
        raise SystemExit(INTERRUPTED) from None
    except (ExperimentRefused, BaselineNotReached, EstateError, ValueError, OSError) as exc:
        raise CommandFailed(None, exc) from exc
    except Exception as exc:
        raise CommandFailed(
            None,
            f"AWS: {exc} (if the fault may still be active, set the switch back to ok or stop the FIS experiment by hand)",
        ) from exc
    finally:
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)

    for result in record.body.results:
        verdict = "Passed" if result.passed else "Failed"
        print(
            f"{result.business_service}: {verdict}, Disruption Duration "
            f"{result.disruption_duration_s} s of {result.impact_tolerance_s} s"
        )
    print(f"{written[0]}: written")
    try:
        runbooks(graph, catalog, clock.now(), out, templates, ledger, only=services)
    except KeyboardInterrupt:
        print(
            f"record kept at {written[0]}, but the Runbooks were not refreshed (interrupted); run `recoverable runbooks`",
            file=sys.stderr,
        )
        raise SystemExit(INTERRUPTED) from None
    except Exception as exc:  # the record is kept; say so in the failure
        raise CommandFailed(
            None,
            f"record kept at {written[0]}, but the Runbooks were not refreshed ({exc}); run `recoverable runbooks`",
        ) from exc


def register(commands: flags.Commands) -> None:
    experiment = commands.add_parser(
        "experiment", help="run one Experiment against the deployed estate and refresh its Runbooks"
    )
    experiment.add_argument("component", help="the Component to disrupt")
    experiment.add_argument(
        "--variant", help="an experiments.yaml entry other than COMPONENT whose target is COMPONENT"
    )
    experiment.set_defaults(run=_run)


def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    experiment(args.component, args.variant)
