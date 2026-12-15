"""The inputs a command reads: load the ones it names, in one fixed order, or raise UnusableInput naming the exact path.

A command asks for what it needs in one call, so either every input is usable or nothing has been done yet:

    inputs = load_inputs(catalog=catalog, graph=graph, ledger=ledger)
    render(inputs.graph, inputs.catalog, inputs.records, ...)

The order is catalog, graph, base graph, Evidence Ledger, Control Map, SLOs, SLI points, Runbook templates, tier data,
cost model, fallback comparison, then the forecast input set under `base` (Evidence Ledger, tier data, SLOs, SLI points, cost model,
observed edges, base Catalog);
the first unusable one is reported (the catalog reports every one of its own errors).
Reading an input that was not asked for raises NotRequested, a programming error.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml
from pydantic import BaseModel, ValidationError

from recoverable.adapters.catalog import load_catalog
from recoverable.adapters.control_map import load_control_map
from recoverable.adapters.errors import InputFileError
from recoverable.adapters.ledger_store import load_records
from recoverable.adapters.slo_file import load_sli_points, load_slos
from recoverable.cli.errors import UnusableInput
from recoverable.core.catalog import CatalogInvalid, parse_catalog
from recoverable.core.model.catalog import Catalog, CompleteCatalog
from recoverable.core.model.control_map import ControlMap
from recoverable.core.model.forecast import CostModel, FallbackComparison, TierData
from recoverable.core.model.graph import Graph, Observed
from recoverable.core.model.slo import SliPoint, SloDefinition
from recoverable.core.runbook import GENERIC_RECOVERY, RECOVERY_DIR

if TYPE_CHECKING:
    from recoverable.core.model.record import Record

TIER_DATA = "change-risk-tier.yaml"
OBSERVED = "state/observed.json"
# The inputs that judge a pull request, all read from its base checkout (AD-8). Each path is relative to `base`.
FORECAST_INPUT_SET = (
    "evidence/ledger",
    "policies",
    "slo",
    "cost-model.yaml",
    OBSERVED,
    "services.yaml",
)


class NotRequested(LookupError):
    """An input was read from `Inputs` without being named to `load_inputs`."""


@dataclass(frozen=True)
class Inputs:
    """The loaded inputs; each property is there only if `load_inputs` was given its path."""

    _values: Mapping[str, Any]

    def _get(self, name: str) -> Any:
        try:
            return self._values[name]
        except KeyError:
            raise NotRequested(f"{name} was not requested from load_inputs") from None

    @property
    def catalog(self) -> CompleteCatalog:
        """The Catalog, complete: every Business Service has a Probe and an Impact Tolerance."""
        return self._get("catalog")

    @property
    def incomplete_catalog(self) -> Catalog:
        """The Catalog, in which a Business Service may lack a Probe or Impact Tolerance (the Resilience Check)."""
        return self._get("incomplete_catalog")

    @property
    def graph(self) -> Graph:
        return self._get("graph")

    @property
    def graph_bytes(self) -> bytes:
        """The graph file's exact bytes, from the same read as `graph`."""
        return self._get("graph_bytes")

    @property
    def base_graph(self) -> Graph:
        return self._get("base_graph")

    @property
    def records(self) -> list[Record]:
        """Every Evidence Ledger record; a missing ledger has none."""
        return self._get("records")

    @property
    def control_map(self) -> ControlMap:
        return self._get("control_map")

    @property
    def slos(self) -> tuple[SloDefinition, ...]:
        return self._get("slos")

    @property
    def sli_points(self) -> tuple[SliPoint, ...]:
        """Every SLI point; a missing directory has none."""
        return self._get("sli_points")

    @property
    def runbook_templates(self) -> dict[str, str]:
        """Every `*.j2` under the directory and its `recovery/`, keyed by relative name."""
        return self._get("runbook_templates")

    @property
    def tier_data(self) -> dict[str, Any] | None:
        """The `change-risk-tier` Policy's data as JSON values; None when the file does not exist (a base from before it)."""
        return self._get("tier_data")

    @property
    def cost_model(self) -> CostModel | None:
        """The cost model `core.forecast` reads; None when the file does not exist (a base from before it)."""
        return self._get("cost_model")

    @property
    def fallback(self) -> FallbackComparison | None:
        """The committed with- and without-fallback comparison; None when the file does not exist."""
        return self._get("fallback")

    @property
    def policies(self) -> Path:
        """The base's Policies directory, which Conftest reads; only its tier data is loaded here."""
        return self._get("policies")

    @property
    def observed(self) -> Observed | None:
        """The base's observed edges; None when the file does not exist."""
        return self._get("observed")

    @property
    def base_catalog(self) -> Catalog:
        """The base's Catalog, read incomplete."""
        return self._get("base_catalog")


def load_inputs(
    *,
    catalog: Path | None = None,
    incomplete_catalog: Path | None = None,
    graph: Path | None = None,
    base_graph: Path | None = None,
    ledger: Path | None = None,
    controls: Path | None = None,
    slos: Path | None = None,
    sli: Path | None = None,
    runbook_templates: Path | None = None,
    tier_data: Path | None = None,
    cost_model: Path | None = None,
    fallback: Path | None = None,
    base: Path | None = None,
) -> Inputs:
    """Load each input given a path; raise UnusableInput naming the exact path of the first that is unusable.

    `incomplete_catalog` is the Catalog read so that a Business Service may lack a Probe or Impact Tolerance,
    as only the Resilience Check allows; give it or `catalog`, not both.

    `base` is the base checkout: it loads the whole FORECAST_INPUT_SET (`records`, `tier_data`, `slos`,
    `sli_points`, `cost_model`, `observed`, `base_catalog`) and names `policies`, so give none of those
    inputs' own arguments with it.
    """
    if catalog is not None and incomplete_catalog is not None:
        raise TypeError("load_inputs: give catalog or incomplete_catalog, not both")
    if base is not None and any(path is not None for path in (ledger, slos, sli, tier_data, cost_model)):
        raise TypeError("load_inputs: give base or the separate paths of its inputs, not both")
    values: dict[str, Any] = {}
    if catalog is not None:
        values["catalog"] = _catalog(catalog, complete=True)
    if incomplete_catalog is not None:
        values["incomplete_catalog"] = _catalog(incomplete_catalog, complete=False)
    if graph is not None:
        values["graph"], values["graph_bytes"] = _graph(graph)
    if base_graph is not None:
        values["base_graph"], _ = _graph(base_graph)
    if ledger is not None:
        values["records"] = _adapter(ledger, load_records)
    if controls is not None:
        values["control_map"] = _adapter(controls, load_control_map)
    if slos is not None:
        values["slos"] = _adapter(slos, load_slos).slos
    if sli is not None:
        values["sli_points"] = _adapter(sli, load_sli_points)
    if runbook_templates is not None:
        values["runbook_templates"] = _runbook_templates(runbook_templates)
    if tier_data is not None:
        data = _optional_yaml(tier_data, TierData, "tier data")
        values["tier_data"] = None if data is None else data.model_dump(mode="json")
    if cost_model is not None:
        values["cost_model"] = _optional_yaml(cost_model, CostModel, "cost model")
    if fallback is not None:
        values["fallback"] = _optional_json(fallback, FallbackComparison)
    if base is not None:
        values.update(_forecast_inputs(base))
    return Inputs(values)


def _forecast_inputs(base: Path) -> dict[str, Any]:
    ledger, policies, slo, cost_model, observed, services = (base / name for name in FORECAST_INPUT_SET)
    loaded = load_inputs(
        ledger=ledger,
        slos=slo / "slos.yaml",
        sli=slo / "sli",
        tier_data=policies / TIER_DATA,
        cost_model=cost_model,
    )
    return {
        **loaded._values,
        "policies": policies,
        "observed": _observed(observed),
        "base_catalog": _catalog(services, complete=False),
    }


def _observed(path: Path) -> Observed | None:
    return _optional_json(path, Observed)


def _optional_json[M: BaseModel](path: Path, model: type[M]) -> M | None:
    """The JSON file at `path` as `model`; None when it does not exist."""
    try:
        return model.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise UnusableInput(path, exc) from exc


def _optional_yaml[M: BaseModel](path: Path, model: type[M], what: str) -> M | None:
    """The YAML file at `path` as `model`; None when it does not exist (a base from before it)."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError) as exc:
        raise UnusableInput(path, exc) from exc
    try:
        return model.model_validate(yaml.safe_load(text))
    except yaml.YAMLError as exc:
        raise UnusableInput(path, exc) from exc
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise UnusableInput(
            path,
            f"not valid {what}: {exc.error_count()} error(s), first: {where + ': ' if where else ''}{first['msg']}",
        ) from exc


def _catalog(path: Path, *, complete: bool) -> Catalog:
    try:
        data = load_catalog(path)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise UnusableInput(path, exc) from exc
    try:
        return parse_catalog(data, complete=complete)
    except CatalogInvalid as exc:
        raise UnusableInput(path, *exc.errors) from exc


def _graph(path: Path) -> tuple[Graph, bytes]:
    try:
        data = path.read_bytes()
        text = data.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        raise UnusableInput(path, exc) from exc
    try:
        return Graph.model_validate_json(text), data
    except ValidationError as exc:
        raise UnusableInput(
            path, f"not a valid graph: {exc.error_count()} error(s), first: {exc.errors()[0]['msg']}"
        ) from exc


def _adapter[T](path: Path, load: Callable[[Path], T]) -> T:
    """`load(path)`; a fault in one file below `path` is reported at that file."""
    try:
        return load(path)
    except InputFileError as exc:
        raise UnusableInput(exc.path, exc.reason) from exc
    except (OSError, ValueError) as exc:
        raise UnusableInput(path, exc) from exc


def _runbook_templates(directory: Path) -> dict[str, str]:
    try:
        sources = {path.name: path.read_text(encoding="utf-8") for path in sorted(directory.glob("*.j2"))}
        sources.update(
            {
                f"{RECOVERY_DIR}/{path.name}": path.read_text(encoding="utf-8")
                for path in sorted((directory / RECOVERY_DIR).glob("*.j2"))
            }
        )
    except (OSError, UnicodeError) as exc:
        raise UnusableInput(directory, exc) from exc
    if "runbook.md.j2" not in sources:
        raise UnusableInput(directory, "no runbook.md.j2 template")
    if GENERIC_RECOVERY not in sources:
        raise UnusableInput(directory, f"no {GENERIC_RECOVERY} template")
    return sources
