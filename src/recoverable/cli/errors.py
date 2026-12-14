"""The one way a command fails: raise `CommandFailed`, and `main` prints it and exits 1."""

from pathlib import Path


class CommandFailed(Exception):
    """A command cannot go on. Prints as `source: problem`, one line per problem, or the bare problems without a source."""

    def __init__(self, source: Path | str | None, problem: object, *more: object) -> None:
        self.source = source
        self.problems = tuple(str(item) for item in (problem, *more))
        super().__init__(str(self))

    def __str__(self) -> str:
        if self.source is None:
            return "\n".join(self.problems)
        return "\n".join(f"{self.source}: {problem}" for problem in self.problems)


class UnusableInput(CommandFailed):
    """An input file or directory the command needs is missing, unreadable or invalid; `source` names the exact path."""
