"""AD-6, AD-2: who builds and writes records, and who reads Terraform and traces."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.p1

BUILDS = "only core.evidence builds records (AD-6)"
WRITES = "only adapters.ledger_store writes records (AD-6)"
NEO4J_ADAPTER = "only cli.graphdb uses the Neo4j adapter (AD-1, AD-3)"
NEO4J_DRIVER = "only adapters.neo4j_graph imports neo4j (AD-3)"
READS = "only cli.discover and cli.check read Terraform and traces (AD-2, AD-8)"
SQL = "no core or published-output module reads the ledger through SQL (AD-3)"
FORECAST = "only core.check imports core.forecast (AD-11)"


def _lint(
    repo_root: Path,
    workspace: Path,
    planted: str | None,
    where: str = "adapters",
    edit: tuple[str, str] | None = None,
) -> subprocess.CompletedProcess:
    """Run lint-imports on a copy of the source, optionally with an extra module in `where` or a module rewritten."""
    shutil.copy(repo_root / "pyproject.toml", workspace)
    shutil.copytree(repo_root / "src", workspace / "src", ignore=shutil.ignore_patterns("__pycache__"))
    if planted:
        module = workspace / f"src/recoverable/{where}/planted.py"
        module.write_text(planted + "\n", encoding="utf-8")
    if edit:
        (workspace / "src/recoverable" / edit[0]).write_text(edit[1], encoding="utf-8")
    # PYTHONPATH puts the copy ahead of the editable install of the real source.
    return subprocess.run(
        [str(Path(sys.executable).with_name("lint-imports")), "--no-cache"],
        cwd=workspace,
        # An empty FORCE_COLOR (CI sets "1") keeps ANSI codes out of the asserted text.
        env=os.environ | {"PYTHONPATH": str(workspace / "src"), "FORCE_COLOR": ""},
        capture_output=True,
        text=True,
    )


@pytest.mark.covers(
    "1.1:AC-4",
    "1.5:AC-1",
    "1.12:verify",
    "1.13:AC-3",
    "2.1:AC-3",
    "2.7:AC-1",
    "3.1:AC-3",
    "3.2:AC-2",
    "3.3:AC-4",
    "3.4:AC-3",
    "3.5:AC-3",
    "4.1:AC-4",
    "4.2:verify",
    "5.1:AC-4",
    "5.2:AC-4",
    "5.4:AC-4",
    "6.2:verify",
    "8.3:verify",
    "10.1:AC-3",
    "10.2:AC-2",
    "10.3:AC-3",
    "12.5:verify",
    "14.1:verify",
)
def test_unmodified_source_keeps_every_contract(repo_root, tmp_path):
    result = _lint(repo_root, tmp_path, None)

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    ("planted", "broken"),
    [
        ("from recoverable.core.model.record import DiscoveryRecord", BUILDS),
        ("from recoverable.core.model import record", BUILDS),
        ("from recoverable.core.model import ledger_format", WRITES),
        ("from recoverable.adapters.terraform import read_plan", READS),
        ("from recoverable.adapters import otel_s3", READS),
        ("from recoverable.core.forecast import forecast", FORECAST),
    ],
)
@pytest.mark.covers("2.1:AC-3", "3.3:AC-3", "6.2:verify", "14.1:verify")
def test_planted_import_breaks_its_contract(repo_root, tmp_path, planted, broken):
    result = _lint(repo_root, tmp_path, planted)

    assert result.returncode != 0
    assert f"{broken} BROKEN" in result.stdout, result.stdout + result.stderr
    assert "recoverable.adapters.planted" in result.stdout


@pytest.mark.parametrize(
    ("where", "planted", "broken"),
    [
        ("core", "from recoverable.adapters import neo4j_graph", NEO4J_ADAPTER),
        ("adapters", "from recoverable.adapters.neo4j_graph import load", NEO4J_ADAPTER),
        ("core", "import neo4j", NEO4J_DRIVER),
        ("adapters", "from neo4j import GraphDatabase", NEO4J_DRIVER),
        ("cli", "import neo4j", NEO4J_DRIVER),
    ],
)
@pytest.mark.covers("10.1:AC-3", "10.3:AC-3")
def test_planted_neo4j_import_breaks_its_contract(repo_root, tmp_path, where, planted, broken):
    result = _lint(repo_root, tmp_path, planted, where)

    assert result.returncode != 0
    assert f"{broken} BROKEN" in result.stdout, result.stdout + result.stderr
    assert f"recoverable.{where}.planted" in result.stdout


@pytest.mark.parametrize(
    "planted",
    ["from recoverable.adapters import ledger_sql", "from recoverable.cli import sql", "import duckdb"],
)
@pytest.mark.covers("12.5:verify")
def test_planted_sql_import_in_core_breaks_the_sql_contract(repo_root, tmp_path, planted):
    result = _lint(repo_root, tmp_path, planted, "core")

    assert result.returncode != 0
    assert f"{SQL} BROKEN" in result.stdout, result.stdout + result.stderr
    assert "recoverable.core.planted" in result.stdout


@pytest.mark.parametrize("module", ["report", "runbooks", "check", "experiment", "discover", "slo", "inputs"])
@pytest.mark.parametrize(
    "planted",
    ["from recoverable.adapters import ledger_sql", "from recoverable.cli import sql", "import duckdb"],
)
@pytest.mark.covers("12.5:verify")
def test_sql_import_in_an_output_wiring_breaks_the_sql_contract(repo_root, tmp_path, module, planted):
    # Appended to the copied module itself: the contract names it, not the whole package.
    source = (repo_root / f"src/recoverable/cli/{module}.py").read_text(encoding="utf-8")
    result = _lint(repo_root, tmp_path, None, edit=(f"cli/{module}.py", f"{source}\n{planted}\n"))

    assert result.returncode != 0
    assert f"{SQL} BROKEN" in result.stdout, result.stdout + result.stderr
    assert f"recoverable.cli.{module}" in result.stdout


@pytest.mark.covers("15.2:verify")
def test_cli_forecast_importing_terraform_or_core_forecast_breaks_its_contract(repo_root, tmp_path):
    source = (repo_root / "src/recoverable/cli/forecast.py").read_text(encoding="utf-8")
    planted = "\nfrom recoverable.adapters import terraform\nfrom recoverable.core import forecast as _f\n"
    result = _lint(repo_root, tmp_path, None, edit=("cli/forecast.py", source + planted))

    assert result.returncode != 0
    assert f"{READS} BROKEN" in result.stdout, result.stdout + result.stderr
    assert f"{FORECAST} BROKEN" in result.stdout, result.stdout + result.stderr


@pytest.mark.covers("14.1:verify")
def test_another_core_module_importing_core_forecast_breaks_its_contract(repo_root, tmp_path):
    result = _lint(repo_root, tmp_path, "from recoverable.core import forecast", "core")

    assert result.returncode != 0
    assert f"{FORECAST} BROKEN" in result.stdout, result.stdout + result.stderr
