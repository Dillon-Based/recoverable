"""The Runbook wiring: reads the graph, catalog and templates, writes Markdown files."""

import argparse
from datetime import datetime
from pathlib import Path

from jinja2 import TemplateError

from recoverable.cli import flags
from recoverable.cli.errors import CommandFailed, UnusableInput
from recoverable.cli.inputs import load_inputs
from recoverable.core.model.catalog import MissingDependencies
from recoverable.core.runbook import diff, render
from recoverable.core.status import dependency_statuses


def runbooks(
    graph: Path,
    catalog: Path,
    as_of: datetime,
    out: Path,
    templates: Path = flags.RUNBOOK_TEMPLATES,
    ledger: Path = flags.LEDGER,
    base_graph: Path | None = None,
    only: frozenset[str] | None = None,
) -> None:
    """Write one `<id>.md` per catalog Business Service into `out`; nothing unless every input is usable.

    A missing `ledger` is an empty one: every Critical Dependency is Untested. With `base_graph`,
    `graph` is the proposed graph: print each changed Runbook's diff and write no files.
    With `only`, just those Business Services' Runbooks are written; every input is still checked.
    """
    inputs = load_inputs(
        catalog=catalog, graph=graph, base_graph=base_graph, ledger=ledger, runbook_templates=templates
    )
    data, parsed, records, sources = inputs.catalog, inputs.graph, inputs.records, inputs.runbook_templates
    base = None if base_graph is None else inputs.base_graph
    try:
        if base is not None:
            for text in diff(base, parsed, data, sources, as_of, records).values():
                print(text, end="")
            return
        rendered = render(parsed, data, sources, as_of, records)
    except MissingDependencies as exc:
        raise UnusableInput(graph, exc) from exc
    except TemplateError as exc:
        raise UnusableInput(templates, exc) from exc
    try:
        out.mkdir(parents=True, exist_ok=True)
        for service_id, text in rendered.items():
            if only is not None and service_id not in only:
                continue
            path = out / f"{service_id}.md"
            with path.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
            print(f"{path}: written")
    except OSError as exc:
        raise CommandFailed(exc.filename or out, exc) from exc
    print(f"overall Coverage: {dependency_statuses(parsed, records, as_of=as_of).overall}")


def register(commands: flags.Commands) -> None:
    runbooks = commands.add_parser("runbooks", help="write one Runbook per Business Service from state/graph.json")
    flags.add_graph(runbooks)
    flags.add_catalog(runbooks)
    flags.add_as_of(runbooks)
    flags.add_ledger(runbooks)
    runbooks.add_argument(
        "--base-graph", type=Path, help="print each Runbook's diff from this graph to --graph and write no files"
    )
    runbooks.add_argument("--out", type=Path, default=Path("runbooks"), help="output directory (default: runbooks)")
    runbooks.set_defaults(run=_run)


def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    runbooks(
        args.graph,
        args.catalog,
        flags.now_or(args.as_of),
        args.out,
        ledger=args.ledger,
        base_graph=args.base_graph,
    )
