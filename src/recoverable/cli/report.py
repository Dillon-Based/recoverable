"""The report wiring: reads the graph, catalog, ledger and template, writes the export and the page."""

import json
from datetime import datetime
from pathlib import Path

from jinja2 import TemplateError

from recoverable.adapters.control_map import load_control_map
from recoverable.adapters.ledger_store import load_records
from recoverable.adapters.slo_file import load_sli_points, load_slos
from recoverable.cli.discover import valid_catalog
from recoverable.cli.errors import CommandFailed
from recoverable.cli.runbooks import _load_graph
from recoverable.core.export import MissingDependencies, build, to_bytes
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
    data = valid_catalog(catalog)
    parsed = _load_graph(graph)
    try:
        records = load_records(ledger)
    except (OSError, UnicodeError, ValueError) as exc:
        raise CommandFailed(ledger, exc) from exc
    try:
        control_map = load_control_map(controls)
    except (OSError, UnicodeError, ValueError) as exc:
        raise CommandFailed(controls, exc) from exc
    try:
        definitions = load_slos(slos).slos
    except ValueError as exc:
        raise CommandFailed(slos, exc) from exc
    try:
        points = load_sli_points(sli)
    except (OSError, UnicodeError, ValueError) as exc:
        raise CommandFailed(sli, exc) from exc
    template = templates / TEMPLATE
    try:
        sources = {TEMPLATE: template.read_text(encoding="utf-8")}
    except (OSError, UnicodeError) as exc:
        raise CommandFailed(template, exc) from exc
    try:
        exported = to_bytes(
            build(parsed, data, records, as_of, control_map=control_map, slos=definitions, points=points)
        )
        # The page is a function of the written file, so render from it re-parsed.
        html = render(json.loads(exported), sources)
    except MissingDependencies as exc:
        raise CommandFailed(graph, exc) from exc
    except TemplateError as exc:
        raise CommandFailed(template, exc) from exc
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
