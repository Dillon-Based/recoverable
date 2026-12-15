"""The report wiring: reads the graph, catalog, ledger and template, writes the export and the page."""

import argparse
import json
from datetime import datetime
from pathlib import Path

from jinja2 import TemplateError

from recoverable.cli import flags
from recoverable.cli.errors import CommandFailed, UnusableInput
from recoverable.cli.inputs import load_inputs
from recoverable.core.export import build, to_bytes
from recoverable.core.model.catalog import MissingDependencies
from recoverable.core.report import TEMPLATE, render


def report(
    graph: Path,
    catalog: Path,
    as_of: datetime,
    out: Path,
    templates: Path,
    ledger: Path,
    controls: Path,
    slos: Path,
    sli: Path,
    fallback: Path,
) -> None:
    """Write `out/data/site-data.json` and `out/index.html`; nothing unless every input is usable.

    A missing `ledger` is an empty one: every Critical Dependency is Untested.
    """
    inputs = load_inputs(
        catalog=catalog, graph=graph, ledger=ledger, controls=controls, slos=slos, sli=sli, fallback=fallback
    )
    template = templates / TEMPLATE
    try:
        sources = {TEMPLATE: template.read_text(encoding="utf-8")}
    except (OSError, UnicodeError) as exc:
        raise UnusableInput(template, exc) from exc
    try:
        exported = to_bytes(
            build(
                inputs.graph,
                inputs.catalog,
                inputs.records,
                as_of,
                control_map=inputs.control_map,
                slos=inputs.slos,
                points=inputs.sli_points,
                fallback=inputs.fallback,
            )
        )
        # The page is a function of the written file, so render from it re-parsed.
        html = render(json.loads(exported), sources)
    except MissingDependencies as exc:
        raise UnusableInput(graph, exc) from exc
    except TemplateError as exc:
        raise UnusableInput(template, exc) from exc
    json_path, html_path = out / "data" / "site-data.json", out / "index.html"
    try:
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_bytes(exported)
        with html_path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(html)
    except OSError as exc:
        raise CommandFailed(exc.filename or out, exc) from exc
    print(f"{json_path}: written")
    print(f"{html_path}: written")


def register(commands: flags.Commands) -> None:
    report = commands.add_parser("report", help="write site/data/site-data.json and the report page site/index.html")
    flags.add_graph(report)
    flags.add_catalog(report)
    flags.add_ledger(report)
    flags.add_controls(report)
    flags.add_slos(report)
    flags.add_sli(report)
    flags.add_fallback(report)
    flags.add_as_of(report, required=True)
    report.add_argument(
        "--templates",
        type=Path,
        default=Path("templates/report"),
        help="report template directory (default: templates/report)",
    )
    report.add_argument("--out", type=Path, default=Path("site"), help="output directory (default: site)")
    report.set_defaults(run=_run)


def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    report(
        args.graph,
        args.catalog,
        args.as_of,
        args.out,
        templates=args.templates,
        ledger=args.ledger,
        controls=args.controls,
        slos=args.slos,
        sli=args.sli,
        fallback=args.fallback,
    )
