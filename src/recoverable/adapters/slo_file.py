"""Load and validate `slo/slos.yaml`."""

from pathlib import Path

import yaml
from pydantic import ValidationError

from recoverable.adapters.catalog import UniqueKeyLoader
from recoverable.core.model.slo import SloFile


def load_slos(path: Path) -> SloFile:
    """Read the file; raise ValueError `path: field: reason` for the first fault."""
    try:
        parsed = yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueKeyLoader)
    except (OSError, yaml.YAMLError) as error:
        raise ValueError(f"{path}: {error}") from error
    try:
        return SloFile.model_validate(parsed)
    except ValidationError as error:
        first = error.errors()[0]
        field = ".".join(str(part) for part in first["loc"]) or "(file)"
        raise ValueError(f"{path}: {field}: {first['msg'].removeprefix('Value error, ')}") from error
