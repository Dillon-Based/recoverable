"""The generated schema files on disk: write them, or report how they differ."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path


def write_schemas(directory: Path, schemas: Mapping[str, bytes]) -> list[Path]:
    """Write every schema into the directory, replacing what is there."""
    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, data in sorted(schemas.items()):
        path = directory / name
        path.write_bytes(data)
        paths.append(path)
    return paths


def schema_drift(directory: Path, schemas: Mapping[str, bytes]) -> list[str]:
    """`path: problem` for every schema that is missing or differs; [] when none do."""
    drift = []
    for name, data in sorted(schemas.items()):
        path = directory / name
        try:
            if path.read_bytes() != data:
                drift.append(f"{path}: differs from the models")
        except FileNotFoundError:
            drift.append(f"{path}: missing")
    return drift
