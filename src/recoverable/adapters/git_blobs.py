"""Git blob ids of files on disk, as `git hash-object` gives them, without needing a git repository."""

import hashlib
from collections.abc import Iterable
from pathlib import Path


def blob_id(data: bytes) -> str:
    """The Git blob id (SHA-1 over `blob <size>\\0` and the bytes)."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def input_versions(base: Path, paths: Iterable[str]) -> dict[str, str]:
    """The blob id of each file under `base / path`, keyed by its path below `base` with `/` separators.

    A path may name a file or a directory (every file below it); one that does not exist adds nothing.
    Raises OSError when a file cannot be read.
    """
    versions: dict[str, str] = {}
    for name in paths:
        root = base / name
        files = [root] if root.is_file() else sorted(p for p in root.rglob("*") if p.is_file())
        for file in files:
            versions[file.relative_to(base).as_posix()] = blob_id(file.read_bytes())
    return dict(sorted(versions.items()))
