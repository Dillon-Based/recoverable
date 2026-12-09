"""The Runbook wiring: reads the graph, catalog and templates, writes Markdown files."""

from datetime import datetime
from pathlib import Path

from jinja2 import TemplateError
from pydantic import ValidationError

from recoverable.adapters.ledger_store import load_records
from recoverable.cli.discover import _fail, valid_catalog
from recoverable.core.model.graph import Graph
from recoverable.core.runbook import GENERIC_RECOVERY, RECOVERY_DIR, MissingDependencies, render
from recoverable.core.status import dependency_statuses


def runbooks(
    graph: Path,
    catalog: Path,
    as_of: datetime,
    out: Path,
    templates: Path = Path("templates/runbook"),
    ledger: Path = Path("evidence/ledger"),
) -> None:
    """Write one `<id>.md` per catalog Business Service into `out`; nothing unless every input is usable.

    A missing `ledger` is an empty one: every Critical Dependency is Untested.
    """
    data = valid_catalog(catalog)
    try:
        parsed = Graph.model_validate_json(graph.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        _fail(graph, exc)
    except ValidationError as exc:
        _fail(graph, f"not a valid graph: {exc.error_count()} error(s), first: {exc.errors()[0]['msg']}")
    try:
        records = load_records(ledger)
    except (OSError, UnicodeError, ValueError) as exc:
        _fail(ledger, exc)
    try:
        sources = {path.name: path.read_text(encoding="utf-8") for path in sorted(templates.glob("*.j2"))}
        sources.update(
            {f"{RECOVERY_DIR}/{path.name}": path.read_text(encoding="utf-8") for path in sorted((templates / RECOVERY_DIR).glob("*.j2"))}
        )
    except (OSError, UnicodeError) as exc:
        _fail(templates, exc)
    if "runbook.md.j2" not in sources:
        _fail(templates, "no runbook.md.j2 template")
    if GENERIC_RECOVERY not in sources:
        _fail(templates, f"no {GENERIC_RECOVERY} template")
    try:
        rendered = render(parsed, data, sources, as_of, records)
    except MissingDependencies as exc:
        _fail(graph, exc)
    except TemplateError as exc:
        _fail(templates, exc)
    try:
        out.mkdir(parents=True, exist_ok=True)
        for service_id, text in rendered.items():
            path = out / f"{service_id}.md"
            with path.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
            print(f"{path}: written")
    except OSError as exc:
        _fail(exc.filename or out, exc)
    print(f"overall Coverage: {dependency_statuses(parsed, records, as_of=as_of).overall}")
