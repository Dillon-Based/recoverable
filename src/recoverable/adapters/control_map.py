"""Load the Control Map from a directory of one YAML file per Framework."""

import hashlib
from pathlib import Path

import yaml

from recoverable.adapters.catalog import UniqueKeyLoader
from recoverable.adapters.errors import InputFileError
from recoverable.core.model.control_map import ControlMap, Framework


def load_control_map(directory: Path) -> ControlMap:
    """Read every visible file; raise InputFileError naming the file and field at fault."""
    if not directory.is_dir():
        raise InputFileError(directory, "Control Map directory does not exist")
    paths = sorted(
        (path for path in directory.iterdir() if not path.name.startswith(".")),
        key=lambda path: path.name.encode(),
    )
    if not paths:
        raise InputFileError(directory, "Control Map directory is empty")

    frameworks: list[Framework] = []
    sources: dict[str, Path] = {}
    entries: list[tuple[str, bytes]] = []
    for path in paths:
        if path.suffix != ".yaml" or not path.is_file():
            raise InputFileError(path, "not a .yaml file")
        data = path.read_bytes()
        try:
            parsed = yaml.load(data.decode("utf-8"), Loader=UniqueKeyLoader)  # noqa: S506 - UniqueKeyLoader is a SafeLoader
            framework = Framework.model_validate(parsed)
        except (yaml.YAMLError, ValueError) as error:
            raise InputFileError(path, error) from error
        first = sources.setdefault(framework.framework_id, path)
        if first != path:
            raise InputFileError(path, f"framework_id: {framework.framework_id!r} already used by {first.name}")
        frameworks.append(framework)
        entries.append((path.name, data))

    return ControlMap(version=_git_tree_id(entries), frameworks=tuple(frameworks))


def _git_tree_id(entries: list[tuple[str, bytes]]) -> str:
    """The id git gives a tree of these regular files, passed in name order."""
    body = b"".join(
        b"100644 " + name.encode() + b"\0" + _git_object_id(b"blob", data).digest() for name, data in entries
    )
    return _git_object_id(b"tree", body).hexdigest()


def _git_object_id(kind: bytes, body: bytes):
    return hashlib.sha1(b"%s %d\0%s" % (kind, len(body), body), usedforsecurity=False)
