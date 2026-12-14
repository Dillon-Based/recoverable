"""The report wiring: reads the graph, catalog, ledger and template, writes the export and the page."""

import json
from datetime import datetime
from pathlib import Path

from jinja2 import TemplateError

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
    templates: Path = Path("templates/report"),
    ledger: Path = Path("evidence/ledger"),
    controls: Path = Path("controls"),
    slos: Path = Path("slo/slos.yaml"),
    sli: Path = Path("slo/sli"),
) -> None:
    """Write `out/data/site-data.json` and `out/index.html`; nothing unless every input is usable.

    A missing `ledger` is an empty one: every Critical Dependency is Untested.
    """
    inputs = load_inputs(catalog=catalog, graph=graph, ledger=ledger, controls=controls, slos=slos, sli=sli)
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
