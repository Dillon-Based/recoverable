from pathlib import Path

import pytest

from recoverable.adapters.slo_file import load_slos

pytestmark = pytest.mark.p2

FIXTURES = Path(__file__).parent.parent / "fixtures" / "slo"
REPO = Path(__file__).parent.parent.parent


def test_the_committed_file_declares_the_three_slos():
    slos = load_slos(REPO / "slo" / "slos.yaml").slos
    assert [(s.id, s.target, s.window_days, s.threshold_seconds) for s in slos] == [
        ("check-latency", 0.95, 28, 120),
        ("check-success", 0.99, 28, None),
        ("evidence-freshness", 0.95, 28, None),
    ]


@pytest.mark.parametrize(
    ("name", "field"),
    [
        ("bad-target.yaml", "slos.0.target"),
        ("missing-window.yaml", "slos.0.window_days"),
        ("unknown-field.yaml", "slos.0.budget"),
    ],
)
def test_malformed_file_is_refused_naming_file_and_field(name, field):
    path = FIXTURES / name
    with pytest.raises(ValueError, match=f"^{path}: {field}: "):
        load_slos(path)


def test_duplicate_ids_are_refused(tmp_path):
    path = tmp_path / "slos.yaml"
    path.write_text(
        "schema_version: 1\nslos:\n"
        + "".join(f"  - {{id: a, name: A, sli: a, target: 0.9, window_days: 28}}\n" for _ in range(2))
    )
    with pytest.raises(ValueError, match="slos.yaml: \\(file\\): slos: id 'a' is declared twice"):
        load_slos(path)


def test_a_boolean_schema_version_is_refused(tmp_path):
    path = tmp_path / "slos.yaml"
    path.write_text("schema_version: true\nslos: []\n")
    with pytest.raises(ValueError, match="slos.yaml: schema_version: "):
        load_slos(path)
