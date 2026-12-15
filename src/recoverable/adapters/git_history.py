"""Read `origin/main` of a git checkout: its first-parent history and the files committed there (AD-13).

Only commits and blobs are read, never the index or the working tree.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

ORIGIN_MAIN = "refs/remotes/origin/main"

# Set inside git hooks, and each would point the commands below somewhere other than the checkout.
_REDIRECTS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
)


class GitHistoryError(RuntimeError):
    """The history cannot be read, so nothing may be concluded from it."""


def fetch_main(checkout: Path) -> None:
    """Bring `origin/main` up to date with the remote's `main`."""
    _git(_full_clone_root(checkout), "fetch", "--quiet", "--no-tags", "origin", f"+refs/heads/main:{ORIGIN_MAIN}")


def first_parent_since_added(checkout: Path, path: str) -> tuple[str, ...]:
    """The first-parent commits of `origin/main` from the oldest one that added `path`, inclusive; oldest first."""
    root = _origin_main_root(checkout)
    added = _git(
        root,
        "log",
        "--first-parent",
        "--diff-merges=first-parent",
        "--no-renames",
        "--diff-filter=A",
        "--no-patch",  # --diff-merges alone would print the merge's diff
        "--no-show-signature",
        "--format=%H",
        ORIGIN_MAIN,
        "--",
        path,
    ).split()
    if not added:
        raise GitHistoryError(f"no first-parent commit of origin/main in {root} added {path}")
    newest_first = _git(root, "rev-list", "--first-parent", ORIGIN_MAIN).split()
    walked = newest_first[: newest_first.index(added[-1]) + 1]
    return tuple(sha.decode() for sha in reversed(walked))


def files_at_origin_main(checkout: Path, directory: str) -> list[tuple[str, bytes]]:
    """The path and content of every file committed below `directory` on `origin/main`; [] when there is none."""
    root = _origin_main_root(checkout)
    listing = _git(root, "ls-tree", "-r", "-z", "--full-tree", ORIGIN_MAIN, "--", directory)
    entries = []
    for entry in listing.split(b"\0"):
        if entry:
            meta, path = entry.split(b"\t", 1)
            entries.append((meta.split()[2], path.decode("utf-8", errors="replace")))
    if not entries:
        return []
    blobs = _git(root, "cat-file", "--batch", stdin=b"".join(oid + b"\n" for oid, _ in entries))
    files, at = [], 0
    for _, path in entries:
        end = blobs.index(b"\n", at)
        header = blobs[at:end].split()
        if len(header) != 3 or header[1] != b"blob":
            raise GitHistoryError(f"cannot read {path} at origin/main in {root}")
        size = int(header[2])
        files.append((path, blobs[end + 1 : end + 1 + size]))
        at = end + 1 + size + 1  # git ends each object with a newline
    return files


def _origin_main_root(checkout: Path) -> Path:
    root = _full_clone_root(checkout)
    if _run(root, "rev-parse", "--verify", "--quiet", f"{ORIGIN_MAIN}^{{commit}}").returncode != 0:
        raise GitHistoryError(f"{root} has no origin/main; fetch it first")
    return root


def _full_clone_root(checkout: Path) -> Path:
    """The top of the working tree; a shallow clone is refused, since its history stops early."""
    top = Path(os.fsdecode(_git(checkout, "rev-parse", "--show-toplevel").removesuffix(b"\n")))
    if _git(top, "rev-parse", "--is-shallow-repository").strip() == b"true":
        raise GitHistoryError(f"{top} is a shallow clone; fetch full history (actions/checkout fetch-depth: 0)")
    return top


def _git(repo: Path, *args: str, stdin: bytes | None = None) -> bytes:
    result = _run(repo, *args, stdin=stdin)
    if result.returncode != 0:
        reason = result.stderr.decode("utf-8", errors="replace").strip()
        raise GitHistoryError(f"git {args[0]} failed in {repo}: {reason}")
    return result.stdout


def _run(repo: Path, *args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    env = {key: value for key, value in os.environ.items() if key not in _REDIRECTS}
    try:
        return subprocess.run(
            ["git", "--no-replace-objects", "-C", str(repo), "-c", "log.follow=false", *args],
            env=env | {"GIT_TERMINAL_PROMPT": "0"},  # a fetch that needs a password fails instead of waiting
            input=stdin,
            capture_output=True,
            check=False,  # _git reports a non-zero exit with git's stderr
        )
    except OSError as error:
        raise GitHistoryError(f"cannot run git: {error}") from error
