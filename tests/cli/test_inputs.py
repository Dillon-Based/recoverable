"""The command inputs: each named input loads, or the first unusable one is reported at its exact path."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from recoverable.cli.errors import UnusableInput
from recoverable.cli.inputs import FORECAST_INPUT_SET, NotRequested, load_inputs
from tests.support.base_dir import base_dir

pytestmark = pytest.mark.p1

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "services.yaml"
GRAPH = ROOT / "state/graph.json"


def test_every_named_input_loads_from_the_committed_files() -> None:
    inputs = load_inputs(
        catalog=CATALOG,
        graph=GRAPH,
        base_graph=GRAPH,
        ledger=ROOT / "tests/fixtures/ledgers/full-coverage-one-failed",
        controls=ROOT / "controls",
        slos=ROOT / "slo/slos.yaml",
        sli=ROOT / "slo/sli",
        runbook_templates=ROOT / "templates/runbook",
        tier_data=ROOT / "policies/change-risk-tier.yaml",
        cost_model=ROOT / "cost-model.yaml",
    )

    assert set(inputs.catalog.services)
    assert inputs.graph == inputs.base_graph and inputs.graph.dependencies
    assert inputs.graph_bytes == GRAPH.read_bytes()
    assert inputs.records and inputs.control_map.frameworks and inputs.slos and inputs.sli_points
    assert {"runbook.md.j2", "recovery/generic.md.j2"} <= set(inputs.runbook_templates)
    assert inputs.tier_data is not None and "aws_db_instance" in inputs.tier_data["stateful_types"]
    assert inputs.cost_model is not None and inputs.cost_model.durations.unmeasured_default_s.label


@pytest.mark.covers("14.4:verify")
def test_base_loads_the_whole_forecast_input_set_from_one_checkout(tmp_path: Path) -> None:
    base = base_dir(tmp_path, sli=ROOT / "slo/sli")

    inputs = load_inputs(base=base)

    assert all((base / name).exists() for name in FORECAST_INPUT_SET)
    assert inputs.records and inputs.slos and inputs.sli_points and inputs.tier_data and inputs.cost_model
    assert inputs.observed is not None and inputs.observed.edges
    assert inputs.policies == base / "policies"
    assert inputs.base_catalog.services["view-balance"].impact_tolerance is not None


@pytest.mark.covers("14.4:verify")
def test_a_base_without_the_optional_inputs_still_loads(tmp_path: Path) -> None:
    catalog = _file(tmp_path / "thin.yaml", _without_probe_and_tolerance(CATALOG.read_text(encoding="utf-8")))
    base = base_dir(tmp_path, ledger=None, policies=None, cost_model=None, observed=None, catalog=catalog)

    inputs = load_inputs(base=base)

    assert (inputs.records, inputs.sli_points, inputs.tier_data, inputs.cost_model, inputs.observed) == (
        [],
        (),
        None,
        None,
        None,
    )
    assert set(inputs.base_catalog.services) == {"make-a-payment", "view-balance"}
    assert all(s.impact_tolerance is None for s in inputs.base_catalog.services.values())


def test_base_and_a_separate_path_of_one_of_its_inputs_is_a_programming_error(tmp_path: Path) -> None:
    with pytest.raises(TypeError, match="not both"):
        load_inputs(base=tmp_path, ledger=tmp_path)


def test_an_input_that_was_not_named_is_a_programming_error() -> None:
    inputs = load_inputs(catalog=CATALOG)

    with pytest.raises(NotRequested, match="graph was not requested"):
        _ = inputs.graph


def test_a_missing_ledger_or_sli_directory_is_empty(tmp_path: Path) -> None:
    inputs = load_inputs(ledger=tmp_path / "no-ledger", sli=tmp_path / "no-sli")

    assert (inputs.records, inputs.sli_points) == ([], ())


def test_missing_tier_data_is_none_a_base_from_before_the_forecast(tmp_path: Path) -> None:
    assert load_inputs(tier_data=tmp_path / "change-risk-tier.yaml").tier_data is None


@pytest.mark.covers("14.2:verify")
def test_tier_data_from_before_the_combining_rule_still_loads(tmp_path: Path) -> None:
    path = _file(
        tmp_path / "change-risk-tier.yaml", "version: 1\nstateful_types: [aws_db_instance]\nforce_replace: {}\n"
    )

    data = load_inputs(tier_data=path).tier_data

    assert data is not None and data["stateful_types"] == ["aws_db_instance"]
    assert data["large_change_resources"] is None and data["combine"] is None
    assert data["controls"] is None


@pytest.mark.covers("14.6:verify")
def test_the_shipped_tier_data_maps_each_tier_to_its_controls() -> None:
    data = load_inputs(tier_data=ROOT / "policies/change-risk-tier.yaml").tier_data

    assert data is not None and data["controls"] == {
        "low": [],
        "medium": ["rollback-tested"],
        "high": ["rollback-tested", "canary", "deploy-window"],
    }


@pytest.mark.covers("14.3:verify")
def test_a_missing_cost_model_is_none_a_base_from_before_the_durations(tmp_path: Path) -> None:
    assert load_inputs(cost_model=tmp_path / "cost-model.yaml").cost_model is None


def test_only_the_incomplete_catalog_accepts_a_business_service_without_probe_or_impact_tolerance(
    tmp_path: Path,
) -> None:
    catalog = tmp_path / "services.yaml"
    catalog.write_text(_without_probe_and_tolerance(CATALOG.read_text(encoding="utf-8")), encoding="utf-8")

    incomplete = load_inputs(incomplete_catalog=catalog).incomplete_catalog
    assert set(incomplete.services) == {"make-a-payment", "view-balance"}
    assert all(s.probe is None and s.impact_tolerance is None for s in incomplete.services.values())
    with pytest.raises(UnusableInput) as raised:
        load_inputs(catalog=catalog)
    assert raised.value.source == catalog


def test_a_command_asks_for_the_catalog_one_way() -> None:
    with pytest.raises(TypeError, match="not both"):
        load_inputs(catalog=CATALOG, incomplete_catalog=CATALOG)


def _without_probe_and_tolerance(text: str) -> str:
    import yaml

    data = yaml.safe_load(text)
    for service in data["services"].values():
        service.pop("probe", None)
        service.pop("impact_tolerance", None)
    return yaml.safe_dump(data)


Fault = Callable[[Path], tuple[dict[str, object], Path, str]]


def _file(path: Path, content: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")
    return path


def _catalog_missing(tmp: Path):
    path = tmp / "services.yaml"
    return {"catalog": path}, path, "No such file or directory"


def _catalog_not_utf8(tmp: Path):
    path = _file(tmp / "services.yaml", b"\xff\xfe")
    return {"catalog": path}, path, "codec can't decode"


def _catalog_bad_yaml(tmp: Path):
    path = _file(tmp / "services.yaml", "services: [\n")
    return {"catalog": path}, path, "while parsing"


def _graph_missing(tmp: Path):
    path = tmp / "graph.json"
    return {"graph": path}, path, "No such file or directory"


def _graph_not_utf8(tmp: Path):
    path = _file(tmp / "graph.json", b"\xff")
    return {"graph": path}, path, "codec can't decode"


def _graph_invalid(tmp: Path):
    path = _file(tmp / "graph.json", "{}")
    return {"graph": path}, path, "not a valid graph: "


def _base_graph_missing(tmp: Path):
    path = tmp / "base.json"
    return {"graph": GRAPH, "base_graph": path}, path, "No such file or directory"


def _ledger_bad_record(tmp: Path):
    path = _file(tmp / "ledger/2026/bad.jsonl", "{not json\n")
    return {"ledger": tmp / "ledger"}, path, ""


def _controls_missing(tmp: Path):
    path = tmp / "controls"
    return {"controls": path}, path, "Control Map directory does not exist"


def _controls_bad_file(tmp: Path):
    path = _file(tmp / "controls/bad.yaml", "links: [")
    return {"controls": tmp / "controls"}, path, ""


def _slos_missing(tmp: Path):
    path = tmp / "slos.yaml"
    return {"slos": path}, path, "No such file or directory"


def _slos_bad_field(tmp: Path):
    path = _file(tmp / "slos.yaml", "schema_version: true\nslos: []\n")
    return {"slos": path}, path, "schema_version: "


def _sli_bad_file(tmp: Path):
    path = _file(tmp / "sli/2026-12-01.jsonl", "{not json\n")
    return {"sli": tmp / "sli"}, path, ""


def _tier_data_bad_yaml(tmp: Path):
    path = _file(tmp / "change-risk-tier.yaml", "stateful_types: [\n")
    return {"tier_data": path}, path, "while parsing"


def _tier_data_bad_field(tmp: Path):
    path = _file(tmp / "change-risk-tier.yaml", "version: true\nstateful_types: []\nforce_replace: {}\n")
    return {"tier_data": path}, path, "not valid tier data: "


def _tier_data_force_replace_not_stateful(tmp: Path):
    text = "version: 1\nstateful_types: [aws_db_instance]\nforce_replace:\n  aws_db_instances: [db_name]\n"
    path = _file(tmp / "change-risk-tier.yaml", text)
    return {"tier_data": path}, path, "aws_db_instances not in stateful_types"


def _tier_data_not_utf8(tmp: Path):
    path = _file(tmp / "change-risk-tier.yaml", b"\xff")
    return {"tier_data": path}, path, "codec can't decode"


def _tier_data_with_combine(tmp: Path, combine: str, problem: str):
    text = f"version: 1\nstateful_types: []\nforce_replace: {{}}\ncombine: {combine}\n"
    path = _file(tmp / "change-risk-tier.yaml", text)
    return {"tier_data": path}, path, problem


def _tier_data_negative_points(tmp: Path):
    return _tier_data_with_combine(tmp, "{points: {large-change: -1}}", "combine.points.large-change: ")


def _tier_data_medium_below_one(tmp: Path):
    return _tier_data_with_combine(tmp, "{thresholds: {medium: 0, high: 3}}", "combine.thresholds.medium: ")


def _tier_data_high_below_medium(tmp: Path):
    return _tier_data_with_combine(tmp, "{thresholds: {medium: 3, high: 2}}", "high 2 is below medium 3")


def _tier_data_unknown_combine_key(tmp: Path):
    return _tier_data_with_combine(tmp, "{weights: {}}", "combine.weights: ")


def _tier_data_with_controls(tmp: Path, controls: str, problem: str):
    text = f"version: 1\nstateful_types: []\nforce_replace: {{}}\ncontrols: {controls}\n"
    path = _file(tmp / "change-risk-tier.yaml", text)
    return {"tier_data": path}, path, problem


def _tier_data_unknown_control(tmp: Path):
    return _tier_data_with_controls(tmp, "{high: [canary, on-call]}", "controls.high.1: ")


def _tier_data_unknown_control_tier(tmp: Path):
    return _tier_data_with_controls(tmp, "{critical: [canary]}", "controls.critical: ")


def _tier_data_repeated_control(tmp: Path):
    return _tier_data_with_controls(tmp, "{high: [canary, canary]}", "repeated control: canary")


def _cost_model_bad_yaml(tmp: Path):
    path = _file(tmp / "cost-model.yaml", "durations: [\n")
    return {"cost_model": path}, path, "while parsing"


def _cost_model_unknown_key(tmp: Path):
    text = (ROOT / "cost-model.yaml").read_text(encoding="utf-8")
    text = text.replace("durations:\n", "durations:\n  breach_minutes: {low: 1, high: 2, label: x}\n")
    path = _file(tmp / "cost-model.yaml", text)
    return {"cost_model": path}, path, "not valid cost model: 1 error(s), first: durations.breach_minutes: "


def _cost_model_low_above_high(tmp: Path):
    text = (ROOT / "cost-model.yaml").read_text(encoding="utf-8").replace("low: 30\n", "low: 3000\n", 1)
    path = _file(tmp / "cost-model.yaml", text)
    return {"cost_model": path}, path, "is above high"


def _pricing(tmp: Path, old: str, new: str, message: str):
    text = (ROOT / "cost-model.yaml").read_text(encoding="utf-8")
    assert old in text
    path = _file(tmp / "cost-model.yaml", text.replace(old, new, 1))
    return {"cost_model": path}, path, message


def _cost_model_weights_not_one(tmp: Path):
    return _pricing(tmp, "bad: 0.05,", "bad: 0.5,", "pricing.scenario_weights.low: ")


def _cost_model_rate_above_one(tmp: Path):
    return _pricing(tmp, "high: 0.8,", "high: 1.8,", "pricing.business_services.make-a-payment.recapture_rate: ")


def _cost_model_credits_not_rising(tmp: Path):
    return _pricing(tmp, "beyond_min: 5,", "beyond_min: 0,", "pricing.business_services.make-a-payment: ")


def _cost_model_empty_pricing(tmp: Path):
    text = (ROOT / "cost-model.yaml").read_text(encoding="utf-8").split("\npricing:\n")[0]
    path = _file(tmp / "cost-model.yaml", text + "\npricing:\n")
    return {"cost_model": path}, path, "pricing: present but empty"


def _base_without_catalog(tmp: Path):
    base = base_dir(tmp, catalog=None)
    return {"base": base}, base / "services.yaml", "No such file or directory"


def _base_without_slos(tmp: Path):
    base = base_dir(tmp, slos=None)
    return {"base": base}, base / "slo/slos.yaml", "No such file or directory"


def _base_bad_observed(tmp: Path):
    base = base_dir(tmp, observed=_file(tmp / "bad.json", "{"))
    return {"base": base}, base / "state/observed.json", "Invalid JSON"


def _templates_without_runbook(tmp: Path):
    path = tmp / "templates"
    path.mkdir()
    return {"runbook_templates": path}, path, "no runbook.md.j2 template"


def _templates_without_generic_recovery(tmp: Path):
    path = tmp / "templates"
    _file(path / "runbook.md.j2", "{{ x }}")
    return {"runbook_templates": path}, path, "no recovery/generic.md.j2 template"


@pytest.mark.parametrize(
    "fault",
    [
        _catalog_missing,
        _catalog_not_utf8,
        _catalog_bad_yaml,
        _graph_missing,
        _graph_not_utf8,
        _graph_invalid,
        _base_graph_missing,
        _ledger_bad_record,
        _controls_missing,
        _controls_bad_file,
        _slos_missing,
        _slos_bad_field,
        _sli_bad_file,
        _templates_without_runbook,
        _templates_without_generic_recovery,
        _tier_data_bad_yaml,
        _tier_data_bad_field,
        _tier_data_force_replace_not_stateful,
        _tier_data_not_utf8,
        _tier_data_negative_points,
        _tier_data_medium_below_one,
        _tier_data_high_below_medium,
        _tier_data_unknown_combine_key,
        _tier_data_unknown_control,
        _tier_data_unknown_control_tier,
        _tier_data_repeated_control,
        _cost_model_bad_yaml,
        _cost_model_unknown_key,
        _cost_model_low_above_high,
        _cost_model_weights_not_one,
        _cost_model_rate_above_one,
        _cost_model_credits_not_rising,
        _cost_model_empty_pricing,
        _base_without_catalog,
        _base_without_slos,
        _base_bad_observed,
    ],
)
def test_an_unusable_input_is_reported_once_at_its_exact_path(tmp_path: Path, fault: Fault) -> None:
    arguments, path, problem = fault(tmp_path)

    with pytest.raises(UnusableInput) as raised:
        load_inputs(**arguments)  # type: ignore[arg-type]

    assert raised.value.source == path
    text = str(raised.value)
    assert text.startswith(f"{path}: ") and problem in text
    # The path is printed once: the reason does not repeat it, apart from an OSError's text or a YAML mark.
    reason = (
        text.removeprefix(f"{path}: ")
        .replace(f"[Errno 2] No such file or directory: '{path}'", "")
        .replace(f'in "{path}"', "")
    )
    assert str(path) not in reason


def test_an_invalid_catalog_reports_every_error_on_its_own_line(tmp_path: Path) -> None:
    catalog = _file(tmp_path / "services.yaml", "services:\n  a: {}\n  b: {}\n")

    with pytest.raises(UnusableInput) as raised:
        load_inputs(catalog=catalog)

    lines = str(raised.value).splitlines()
    assert len(lines) > 1 and all(line.startswith(f"{catalog}: ") for line in lines)


def test_the_first_unusable_input_in_the_fixed_order_is_the_one_reported(tmp_path: Path) -> None:
    # Named in reverse order; the catalog is still checked first, then the graph.
    bad = {
        "runbook_templates": tmp_path / "templates",
        "sli": _file(tmp_path / "sli/x.jsonl", "{").parent,
        "slos": tmp_path / "slos.yaml",
        "controls": tmp_path / "controls",
        "ledger": _file(tmp_path / "ledger/x.jsonl", "{").parent,
        "graph": tmp_path / "graph.json",
        "catalog": tmp_path / "services.yaml",
    }
    reported = []
    for name in reversed(list(bad)):
        with pytest.raises(UnusableInput) as raised:
            load_inputs(**bad)  # type: ignore[arg-type]
        reported.append(raised.value.source)
        bad[name] = {"catalog": CATALOG, "graph": GRAPH}.get(name, tmp_path / f"fine-{name}")
        if name in {"ledger", "sli"}:
            bad[name] = tmp_path / f"absent-{name}"  # a missing one is empty, not unusable
        if name == "controls":
            bad[name] = ROOT / "controls"
        if name == "slos":
            bad[name] = ROOT / "slo/slos.yaml"

    assert reported == [
        tmp_path / "services.yaml",
        tmp_path / "graph.json",
        tmp_path / "ledger/x.jsonl",
        tmp_path / "controls",
        tmp_path / "slos.yaml",
        tmp_path / "sli/x.jsonl",
        tmp_path / "templates",
    ]


@pytest.mark.parametrize(
    ("argv", "bad_file", "directory"),
    [
        (["runbooks", "--ledger", "{tmp}/ledger"], "ledger/2026/bad.jsonl", "ledger"),
        (["report", "--sli", "{tmp}/sli", "--as-of", "2026-12-07T12:00:00Z"], "sli/2026-12-01.jsonl", "sli"),
    ],
)
def test_main_prints_the_exact_path_once_and_exits_1(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    bad_file: str,
    directory: str,
) -> None:
    from recoverable.cli.main import main

    bad = _file(tmp_path / bad_file, "{not json\n")
    monkeypatch.chdir(ROOT)
    command = [part.replace("{tmp}", str(tmp_path)) for part in argv]
    monkeypatch.setattr("sys.argv", ["recoverable", *command, "--out", str(tmp_path / "out")])

    with pytest.raises(SystemExit) as exit_:
        main()

    err = capsys.readouterr().err
    assert exit_.value.code == 1
    assert err.startswith(f"{bad}: ")
    assert err.count(str(tmp_path / directory)) == 1  # not `<dir>: <dir>/<file>: ...`
    assert not (tmp_path / "out").exists()
