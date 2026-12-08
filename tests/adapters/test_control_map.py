"""Loading the Control Map and versioning it as git would."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from recoverable.adapters.control_map import load_control_map

pytestmark = pytest.mark.p1

VALID = """\
framework_id: fw
allowlist: [fw:A]
links:
  - record_kind: discovery
    control: fw:A
    rationale: why
    citation: where
    verified_against: {source: where, date: 2026-12-08}
"""


@pytest.fixture
def directory(tmp_path: Path) -> Path:
    path = tmp_path / "controls"
    path.mkdir()
    return path


def test_version_is_the_git_tree_id_of_the_files_read(directory, repo_root, tmp_path):
    shutil.copy(repo_root / "controls/nist-csf-2.0.yaml", directory)
    (directory / "Z.yaml").write_text(VALID, encoding="utf-8")
    (directory / "a.yaml").write_text(VALID.replace("fw", "other"), encoding="utf-8")
    environment = os.environ | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(tmp_path), *args],
            check=True, capture_output=True, text=True, env=environment,
        ).stdout.strip()

    git("init", "--quiet")
    git("add", "controls")
    expected = git("write-tree", "--prefix=controls/")
    (directory / ".hidden").write_text("skipped", encoding="utf-8")

    assert load_control_map(directory).version == expected


@pytest.mark.parametrize(
    ("content", "field"),
    [
        (VALID + "framework_id: again\n", "framework_id"),
        (VALID + "    citation: again\n", "citation"),
        (VALID + "owner: me\n", "owner"),
        (VALID + "    when: always\n", "when"),
        (VALID.replace("record_kind: discovery", "record_kind: Discovery"), "record_kind"),
        (VALID.replace("    rationale: why\n", ""), "rationale"),
        (VALID.replace("allowlist: [fw:A]\n", ""), "allowlist"),
        (VALID.replace("citation: where", "citation: ''"), "citation"),
        ("", "bad.yaml"),
        ("links: [", "bad.yaml"),
    ],
)
def test_bad_file_is_refused_naming_file_and_field(directory, content, field):
    (directory / "bad.yaml").write_text(content, encoding="utf-8")

    with pytest.raises(ValueError, match=re.escape(field)) as raised:
        load_control_map(directory)

    assert "bad.yaml" in str(raised.value)


def test_duplicate_framework_id_is_refused(directory):
    (directory / "one.yaml").write_text(VALID, encoding="utf-8")
    (directory / "two.yaml").write_text(VALID, encoding="utf-8")

    with pytest.raises(ValueError, match=r"two\.yaml: framework_id"):
        load_control_map(directory)


EXPERIMENT = VALID.replace("record_kind: discovery", "record_kind: experiment")


@pytest.mark.parametrize(
    "content",
    [
        VALID + "    when: {third_party_target: true}\n",
        EXPERIMENT + "    when:\n",
        EXPERIMENT + "    when: {}\n",
        EXPERIMENT + "    when: {third_party_target: true, region: eu}\n",
        EXPERIMENT + "    when: {third_party_target: 'true'}\n",
        EXPERIMENT + "    when: {third_party_target: 1}\n",
        EXPERIMENT + "    when: {third_party_target: null}\n",
    ],
    ids=["discovery", "null", "empty", "unknown-key", "string", "integer", "null-value"],
)
def test_bad_condition_is_refused_naming_file_and_when(directory, content):
    (directory / "bad.yaml").write_text(content, encoding="utf-8")

    with pytest.raises(ValueError, match=r"bad\.yaml: [\s\S]*links\.0\.when"):
        load_control_map(directory)


@pytest.mark.parametrize("value", [True, False])
def test_condition_on_an_experiment_link_is_loaded(directory, value):
    content = EXPERIMENT + f"    when: {{third_party_target: {str(value).lower()}}}\n"
    (directory / "fw.yaml").write_text(content, encoding="utf-8")

    (link,) = load_control_map(directory).frameworks[0].links

    assert link.when.third_party_target is value


@pytest.mark.parametrize("name", ["notes.md", "fw.yml", "nested"])
def test_visible_entry_that_is_not_a_yaml_file_is_refused(directory, name):
    (directory / "fw.yaml").write_text(VALID, encoding="utf-8")
    if name == "nested":
        (directory / name).mkdir()
    else:
        (directory / name).write_text(VALID, encoding="utf-8")

    with pytest.raises(ValueError, match=re.escape(name)):
        load_control_map(directory)


@pytest.mark.parametrize("create", [False, True], ids=["missing", "empty"])
def test_missing_or_empty_directory_is_refused(tmp_path, create):
    path = tmp_path / "no-controls"
    if create:
        path.mkdir()

    with pytest.raises(ValueError, match="no-controls"):
        load_control_map(path)
