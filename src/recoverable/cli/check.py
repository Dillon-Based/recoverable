"""`recoverable check`: reads two graphs, the catalog and the ledger; prints the comment, writes nothing."""

from datetime import datetime
from pathlib import Path

from jinja2 import TemplateError

from recoverable.adapters.ledger_store import load_records
from recoverable.cli.discover import _fail, valid_catalog
from recoverable.cli.runbooks import _load_graph, load_templates
from recoverable.core.check import build
from recoverable.core.runbook import MissingDependencies


def check(base_graph: Path, head_graph: Path, catalog: Path, ledger: Path, as_of: datetime) -> None:
    """Print the Resilience Check comment; exit 1 naming the path of any unusable input, printing nothing."""
    data = valid_catalog(catalog)
    base = _load_graph(base_graph)
    head = _load_graph(head_graph)
    try:
        records = load_records(ledger)
    except (OSError, UnicodeError, ValueError) as exc:
        _fail(ledger, exc)
    templates = load_templates(Path("templates/runbook"))
    for path, graph in ((base_graph, base), (head_graph, head)):
        missing = sorted(set(data["services"]) - {d.business_service for d in graph.dependencies})
        if missing:
            _fail(path, MissingDependencies(f"Business Service {missing[0]!r} has no Dependencies in the graph; it predates the catalog"))
    try:
        comment = build(base, head, data, templates, as_of, records)
    except TemplateError as exc:
        _fail(Path("templates/runbook"), exc)
    print(comment, end="")
