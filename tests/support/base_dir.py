"""A base checkout for `recoverable check --base`, copied from fixtures: the forecast input set."""

from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LEDGER = ROOT / "tests/fixtures/ledgers/full-coverage-one-failed"
POLICIES = ROOT / "policies"
SLOS = ROOT / "slo/slos.yaml"
COST_MODEL = ROOT / "cost-model.yaml"
OBSERVED = ROOT / "tests/fixtures/estate/observed.json"
CATALOG = ROOT / "tests/fixtures/services-180.yaml"


def base_dir(
    parent: Path,
    *,
    name: str = "base",
    ledger: Path | None = LEDGER,
    policies: Path | None = POLICIES,
    slos: Path | None = SLOS,
    sli: Path | None = None,
    cost_model: Path | None = COST_MODEL,
    observed: Path | None = OBSERVED,
    catalog: Path | None = CATALOG,
) -> Path:
    """Build `parent/name` from the given sources and return it; a source that is None or missing is left out.

    There are no SLI points unless `sli` gives some, so the committed ones never add an Error budget section.
    """
    base = parent / name
    base.mkdir()
    for source, target in (
        (ledger, "evidence/ledger"),
        (policies, "policies"),
        (slos, "slo/slos.yaml"),
        (sli, "slo/sli"),
        (cost_model, "cost-model.yaml"),
        (observed, "state/observed.json"),
        (catalog, "services.yaml"),
    ):
        if source is None or not source.exists():
            continue
        path = base / target
        path.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, path)
        else:
            shutil.copyfile(source, path)
    return base
