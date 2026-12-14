"""Read the exclusion list of Unmanaged Resources: plain data, one reason per line."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import TypeAdapter, ValidationError

from recoverable.adapters.catalog import load_catalog
from recoverable.core.unmanaged import Exclusion

_LINE = TypeAdapter(Exclusion)


class ExclusionError(ValueError):
    """The exclusion file is not usable."""


def load_exclusions(path: Path) -> tuple[Exclusion, ...]:
    """The lines of `exclusions:` in `path`. Raises OSError and ExclusionError naming the line."""
    try:
        document = load_catalog(path)
    except (UnicodeError, yaml.YAMLError) as exc:
        raise ExclusionError(f"not YAML: {exc}") from None
    if (
        not isinstance(document, dict)
        or set(document) != {"exclusions"}
        or not isinstance(document["exclusions"], list)
    ):
        raise ExclusionError("must be a mapping with one key, `exclusions`, holding a list")
    lines = []
    for number, line in enumerate(document["exclusions"], start=1):
        try:
            lines.append(_LINE.validate_python(line))
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(map(str, first["loc"]))
            raise ExclusionError(f"exclusions[{number}]{'.' + where if where else ''}: {first['msg']}") from None
    return tuple(lines)
