"""The error an adapter raises for an input file it cannot use, naming the exact file."""

from pathlib import Path


class InputFileError(ValueError):
    """`path` is the exact file or directory at fault, which may sit below the one the caller named; prints as `path: reason`."""

    def __init__(self, path: Path, reason: object) -> None:
        self.path = path
        self.reason = str(reason)
        super().__init__(f"{path}: {self.reason}")
