"""The Runbook wiring: reads the graph, catalog and templates, writes Markdown files."""

from datetime import datetime
from pathlib import Path

from jinja2 import TemplateError
from pydantic import ValidationError

from recoverable.adapters.ledger_store import load_records
from recoverable.cli.discover import valid_catalog
from recoverable.cli.errors import CommandFailed
from recoverable.core.model.graph import Graph
from recoverable.core.runbook import GENERIC_RECOVERY, RECOVERY_DIR, MissingDependencies, diff, render
from recoverable.core.status import dependency_statuses


def _load_graph(path: Path) -> Graph:
    try:
        return Graph.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        raise CommandFailed(path, exc) from exc
    except ValidationError as exc:
        raise CommandFailed(
            path, f"not a valid graph: {exc.error_count()} error(s), first: {exc.errors()[0]['msg']}"
        ) from exc


def load_templates(templates: Path) -> dict[str, str]:
    """Every `*.j2` under `templates` and `templates/recovery`, keyed by relative name; exit 1 if unusable."""
    try:
        sources = {path.name: path.read_text(encoding="utf-8") for path in sorted(templates.glob("*.j2"))}
        sources.update(
            {
                f"{RECOVERY_DIR}/{path.name}": path.read_text(encoding="utf-8")
                for path in sorted((templates / RECOVERY_DIR).glob("*.j2"))
            }
        )
    except (OSError, UnicodeError) as exc:
        raise CommandFailed(templates, exc) from exc
    if "runbook.md.j2" not in sources:
        raise CommandFailed(templates, "no runbook.md.j2 template")
    if GENERIC_RECOVERY not in sources:
        raise CommandFailed(templates, f"no {GENERIC_RECOVERY} template")
    return sources


def runbooks(
    graph: Path,
    catalog: Path,
    as_of: datetime,
    out: Path,
    templates: Path = Path("templates/runbook"),
    ledger: Path = Path("evidence/ledger"),
    base_graph: Path | None = None,
    only: frozenset[str] | None = None,
) -> None:
    """Write one `<id>.md` per catalog Business Service into `out`; nothing unless every input is usable.

    A missing `ledger` is an empty one: every Critical Dependency is Untested. With `base_graph`,
    `graph` is the proposed graph: print each changed Runbook's diff and write no files.
    With `only`, just those Business Services' Runbooks are written; every input is still checked.
    """
    data = valid_catalog(catalog)
    parsed = _load_graph(graph)
    base = None if base_graph is None else _load_graph(base_graph)
    try:
        records = load_records(ledger)
    except (OSError, UnicodeError, ValueError) as exc:
        raise CommandFailed(ledger, exc) from exc
    sources = load_templates(templates)
    try:
        if base is not None:
            for text in diff(base, parsed, data, sources, as_of, records).values():
                print(text, end="")
            return
        rendered = render(parsed, data, sources, as_of, records)
    except MissingDependencies as exc:
        raise CommandFailed(graph, exc) from exc
    except TemplateError as exc:
        raise CommandFailed(templates, exc) from exc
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
