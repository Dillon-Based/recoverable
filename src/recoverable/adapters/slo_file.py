"""Load and validate `slo/slos.yaml`."""

from pathlib import Path

import yaml
from pydantic import ValidationError

from recoverable.adapters.catalog import UniqueKeyLoader
from recoverable.adapters.errors import InputFileError
from recoverable.core.model.slo import SliPoint, SloFile
from recoverable.core.slo import parse_points


def load_slos(path: Path) -> SloFile:
    """Read the file; raise InputFileError `path: field: reason` for the first fault."""
    try:
        parsed = yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueKeyLoader)  # noqa: S506 - UniqueKeyLoader is a SafeLoader
    except (OSError, yaml.YAMLError) as error:
        raise InputFileError(path, error) from error
    try:
        return SloFile.model_validate(parsed)
    except ValidationError as error:
        first = error.errors()[0]
        field = ".".join(str(part) for part in first["loc"]) or "(file)"
        raise InputFileError(path, f"{field}: {first['msg'].removeprefix('Value error, ')}") from error


def load_sli_points(root: Path) -> tuple[SliPoint, ...]:
    """Every `*.jsonl` under `root`, sorted by name; a missing directory has no points. Raise InputFileError naming the file."""
    if not root.is_dir():
        return ()
    points: list[SliPoint] = []
    for path in sorted(root.glob("*.jsonl")):
        try:
            points.extend(parse_points(path.read_bytes()))
        except (OSError, UnicodeError, ValueError) as error:
            raise InputFileError(path, error) from error
    return tuple(points)
