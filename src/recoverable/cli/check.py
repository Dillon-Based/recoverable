"""The Resilience Check wiring: with the plans, the only module besides `cli.discover` that reads Terraform (AD-2, AD-8).

Reads two graphs, or two plans and the observed edges, plus the catalog, the ledger and the Pipeline SLOs; prints the comment, writes nothing; with `--post-to` it also posts it.
"""

import os
import sys
from datetime import datetime
from pathlib import Path

import yaml
from jinja2 import TemplateError

from recoverable.adapters.catalog import load_catalog
from recoverable.adapters.conftest import ConftestError, ConftestMissing, evaluate
from recoverable.adapters.github import GithubError, upsert_comment
from recoverable.adapters.ledger_store import load_records
from recoverable.adapters.slo_file import load_sli_points, load_slos
from recoverable.adapters.terraform import planned_resources, read_plan
from recoverable.cli.discover import _fail
from recoverable.cli.runbooks import _load_graph, load_templates
from recoverable.core.catalog import business_services, lenient_errors
from recoverable.core.check import build, gating
from recoverable.core.graph import EntryPointNotFound
from recoverable.core.graph import build as build_graph
from recoverable.core.model.graph import Graph, Observed
from recoverable.core.policy_input import build as build_policy_input
from recoverable.core.policy_input import to_bytes
from recoverable.core.runbook import MissingDependencies


def _catalog(path: Path) -> dict:
    """The parsed catalog; a Business Service without a Probe or Impact Tolerance is still usable here."""
    try:
        data = load_catalog(path)
    except (OSError, UnicodeError, ValueError, yaml.YAMLError) as exc:
        _fail(path, exc)
    errors = lenient_errors(data)
    if errors or not isinstance(data, dict):  # every non-mapping has an error
        for error in errors:
            print(f"{path}: {error}", file=sys.stderr)
        raise SystemExit(1)
    return data


def _plan_graph(plan: Path, data: dict, observed: Observed, as_of: datetime, catalog: Path) -> Graph:
    try:
        snapshot = read_plan(plan)
    except OSError as exc:
        _fail(exc.filename or plan, exc)
    except ValueError as exc:
        _fail(plan, exc)
    try:
        return build_graph(snapshot, "plan", as_of, business_services(data), observed)
    except EntryPointNotFound as exc:
        _fail(catalog, exc)
    except ValueError as exc:
        _fail(plan, exc)


def check(
    base_graph: Path | None,
    head_graph: Path | None,
    catalog: Path,
    ledger: Path,
    as_of: datetime,
    base_plan: Path | None = None,
    head_plan: Path | None = None,
    observed: Path | None = None,
    post_to: tuple[str, int] | None = None,
    policies: Path = Path("policies"),
    slos: Path = Path("slo/slos.yaml"),
    sli: Path = Path("slo/sli"),
) -> None:
    """Print the Resilience Check comment; exit 1 naming the path of any unusable input, printing nothing.

    The graphs come from `base_graph` and `head_graph`, or from `base_plan` and `head_plan` with the
    `observed` edges of the base commit; both use `as_of`. With `post_to` (repository, pull request number) the comment is
    also posted with `GITHUB_TOKEN` at `GITHUB_API_URL`; a missing token exits 1 before anything is read, and a failed post exits 1 after the comment is printed. A gating Policy Finding also exits 1, after printing and posting. A missing `ledger` means every Dependency is Untested.
    The Pipeline SLOs in `slos` are evaluated over the points in `sli` (a missing directory has none); an exhausted budget
    adds the advisory Error budget section and never changes the exit code.
    """
    token = os.environ.get("GITHUB_TOKEN") or ""
    if post_to is not None and not token:
        print("GITHUB_TOKEN is not set; nothing was posted", file=sys.stderr)
        raise SystemExit(1)
    data = _catalog(catalog)
    if base_plan is not None:
        if head_plan is None or observed is None:
            raise TypeError("check: base_plan needs head_plan and observed")
        try:
            edges = Observed.model_validate_json(observed.read_bytes())
        except (OSError, ValueError) as exc:
            _fail(observed, exc)
        base = _plan_graph(base_plan, data, edges, as_of, catalog)
        head = _plan_graph(head_plan, data, edges, as_of, catalog)
        try:
            resources = planned_resources(head_plan)
        except OSError as exc:
            _fail(exc.filename or head_plan, exc)
        except ValueError as exc:
            _fail(head_plan, exc)
        base_graph, head_graph = base_plan, head_plan
    else:
        if base_graph is None or head_graph is None:
            raise TypeError("check: needs base_graph and head_graph, or base_plan, head_plan and observed")
        resources = []
        base = _load_graph(base_graph)
        head = _load_graph(head_graph)
    try:
        records = load_records(ledger)
    except (OSError, UnicodeError, ValueError) as exc:
        _fail(ledger, exc)
    try:
        definitions = load_slos(slos).slos
    except ValueError as exc:
        _fail(slos, exc)
    try:
        points = load_sli_points(sli)
    except (OSError, UnicodeError, ValueError) as exc:
        _fail(sli, exc)
    templates = load_templates(Path("templates/runbook"))
    for path, graph in ((base_graph, base), (head_graph, head)):
        missing = sorted(set(data["services"]) - {d.business_service for d in graph.dependencies})
        if missing:
            _fail(
                path,
                MissingDependencies(
                    f"Business Service {missing[0]!r} has no Dependencies in the graph; it predates the catalog"
                ),
            )
    try:
        findings = evaluate(to_bytes(build_policy_input(base, head, data, as_of, records, resources)), policies)
    except ConftestError as exc:
        _fail("conftest" if isinstance(exc, ConftestMissing) else policies, exc)
    try:
        comment = build(base, head, data, templates, as_of, records, findings, slos=definitions, points=points)
    except TemplateError as exc:
        _fail(Path("templates/runbook"), exc)
    print(comment, end="")
    if post_to is not None:
        repo, number = post_to
        try:
            upsert_comment(repo, number, comment, token, os.environ.get("GITHUB_API_URL") or "https://api.github.com")
        except GithubError as exc:
            print(f"could not post the comment to {repo}#{number}: {exc}", file=sys.stderr)
            raise SystemExit(1) from None
    if gating(findings):
        raise SystemExit(1)
