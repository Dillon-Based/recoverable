"""The Runbook wiring: reads the graph, catalog and templates, writes Markdown files."""

from datetime import datetime
from pathlib import Path

from jinja2 import TemplateError
from pydantic import ValidationError

from recoverable.cli.discover import _fail, valid_catalog
from recoverable.core.model.graph import Graph
from recoverable.core.runbook import MissingDependencies, render


def runbooks(
    graph: Path,
    catalog: Path,
    as_of: datetime,
    out: Path,
    templates: Path = Path("templates/runbook"),
) -> None:
    """Write one `<id>.md` per catalog Business Service into `out`; nothing unless every input is usable."""
    data = valid_catalog(catalog)
    try:
        parsed = Graph.model_validate_json(graph.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        _fail(graph, exc)
    except ValidationError as exc:
        _fail(graph, f"not a valid graph: {exc.error_count()} error(s), first: {exc.errors()[0]['msg']}")
    try:
        sources = {path.name: path.read_text(encoding="utf-8") for path in sorted(templates.glob("*.j2"))}
    except (OSError, UnicodeError) as exc:
        _fail(templates, exc)
    if "runbook.md.j2" not in sources:
        _fail(templates, "no runbook.md.j2 template")
    try:
        rendered = render(parsed, data, sources, as_of)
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
