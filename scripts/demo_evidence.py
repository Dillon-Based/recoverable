"""Record evidence from the operator's demo and teardown commands."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from recoverable.adapters import live_results
from scripts.demo_observations import demo_observations

DEMO = "make demo"
DOWN = "make demo-down"
COMBINED = "7.6:verify"
TEARDOWN = ("1.1:AC-3", "1.10:AC-1")
TRACE_BUCKET = "1.9:AC-4"
LEDGER = Path("evidence/ledger")
GENERATED = ("state/graph.json", "state/observed.json", "what-if/redis-fallback-forecast.json")


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True).strip()


def unexpected_changes(recording_paths: tuple[Path, Path], *, allow_generated: bool) -> bool:
    tracked = git("diff", "--name-only", "--no-renames", "-z", "HEAD").split("\0")
    untracked = git("ls-files", "-z", "--others", "--exclude-standard").split("\0")
    own_outputs = {str(path.relative_to(Path.cwd())) for path in recording_paths if path.is_relative_to(Path.cwd())}
    changed = (set(filter(None, untracked)) - own_outputs) | set(filter(None, tracked))
    if not allow_generated:
        return bool(changed)
    existing_ledger_changes = git("diff", "--name-only", "--diff-filter=DMRTUXB", "HEAD", "--", str(LEDGER))
    return bool(existing_ledger_changes) or any(
        path not in GENERATED
        and not Path(path).match("runbooks/*.md")
        and not (Path(path).is_relative_to(LEDGER) and path.endswith(".jsonl"))
        for path in changed
    )


def read_text(path: Path) -> str:
    try:
        return path.read_text().strip()
    except FileNotFoundError:
        return ""


def read_session(path: Path) -> dict:
    try:
        session = json.loads(read_text(path))
    except ValueError:
        return {}
    return session if isinstance(session, dict) else {}


def deploy_observation(progress: Path) -> tuple[str, str]:
    try:
        rows = [json.loads(line) for line in read_text(progress / "probes").splitlines()]
        passing = {row["service"] for row in rows if row["ok"] is True}
    except (OSError, KeyError, TypeError, ValueError):
        passing = set()
    if {"make-a-payment", "view-balance"} <= passing:
        return (
            "pass",
            "Built and pushed service images, stabilized ECS, and received successful payment and balance Probes through the ALB.",
        )
    return "blocked", "Successful payment and balance observations through the deployed ALB were not both recorded."


def teardown_observations(progress: Path, status: int, *, paired: bool) -> dict[str, tuple[str, str]]:
    if status:
        teardown = ("fail", f"make demo-down exited {status}; destroy and clean teardown were not both established.")
    elif not read_text(progress / "state-before"):
        teardown = ("blocked", "There was no verified managed estate before destroy.")
    elif not paired:
        teardown = (
            "blocked",
            "The teardown verifier was clean, but no matching deployment observation establishes a full estate before destroy.",
        )
    elif (progress / "bootstrap-ok").exists():
        teardown = (
            "pass",
            "Destroyed a managed estate, the teardown verifier was clean, and the bootstrap state bucket still responded to HeadBucket.",
        )
    else:
        teardown = (
            "blocked",
            "Destroy and the teardown check passed; post-destroy access to the bootstrap bucket was not verified.",
        )
    rows = dict.fromkeys(TEARDOWN, teardown)
    if status:
        rows[TRACE_BUCKET] = teardown
    elif (progress / "trace-bucket-removed").exists():
        rows[TRACE_BUCKET] = (
            "pass",
            "The trace bucket contained exported objects before destroy and was absent from the owned-bucket inventory after the clean teardown.",
        )
    else:
        rows[TRACE_BUCKET] = (
            "blocked",
            "Could not verify both exported objects before teardown and trace bucket removal afterward.",
        )
    return rows


def save(manifest: Path, source: str, producer: str, verdicts: dict[str, tuple[str, str]]) -> None:
    if not verdicts:
        return
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    results = [
        record
        for criterion, (status, note) in verdicts.items()
        for record in live_results.observed(
            DEMO if criterion == COMBINED else producer, [criterion], status, note, now, source
        )
    ]
    live_results.record(manifest, results, source, now, producer=producer, dirty=not source)
    print(f"{producer}: wrote {len(results)} criterion result(s) to {manifest}", file=sys.stderr)


def run(command: str, manifest: Path, launch_marker: Path) -> int:
    manifest = manifest.resolve()
    session_path = manifest.with_suffix(".demo-session.json")
    recording_paths = (manifest, session_path)
    before = set(LEDGER.rglob("*.jsonl")) if command == "demo" else set()
    session: dict = {}
    identity = {
        "checkout": str(Path.cwd()),
        "bucket": os.environ.get("RECOVERABLE_STATE_BUCKET", ""),
    }
    head, source, expected_graph = "", "", ""
    try:
        if command == "down":
            session = read_session(session_path)
        head = git("rev-parse", "HEAD")
        same_checkout = all(session.get(key) == value for key, value in identity.items())
        continuing = command == "down" and same_checkout and session.get("source_sha") == head
        if not unexpected_changes(recording_paths, allow_generated=continuing):
            source = head
        if command == "demo":
            expected_graph = git("show", "HEAD:state/graph.json")
            # Replace the pending attempt before deployment. A failed or interrupted new
            # attempt must not leave a previous composite pass looking like its result.
            live_results.write(session_path, {})
            save(manifest, source, DEMO, {COMBINED: ("blocked", "Waiting for this demo and its teardown to finish.")})
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"demo evidence setup: {type(error).__name__}", file=sys.stderr)

    with TemporaryDirectory(prefix="recoverable-demo-evidence-") as temporary:
        progress = Path(temporary)
        launch_marker.write_text("started\n")
        result = subprocess.run(
            ["bash", "scripts/demo.sh", command],
            env={
                **os.environ,
                "RECOVERABLE_DEMO_EVIDENCE_DIR": temporary,
                "RECOVERABLE_DEMO_EVIDENCE_PYTHON": sys.executable,
            },
            check=False,
        )
        status = result.returncode
        try:
            if git("rev-parse", "HEAD") != head or unexpected_changes(recording_paths, allow_generated=True):
                source = ""
            estate = read_text(progress / "estate")
            if command == "demo":
                new_files = sorted(set(LEDGER.rglob("*.jsonl")) - before)
                verdicts = demo_observations(new_files, expected_graph, progress, status)
                verdicts["1.1:AC-1"] = (
                    deploy_observation(progress)
                    if (progress / "deployed").exists()
                    else ("blocked", "The deployment did not reach a verified ALB.")
                )
                demo_verdict, demo_note = verdicts[COMBINED]
                if demo_verdict == "pass":
                    verdicts[COMBINED] = ("blocked", f"{demo_note} Awaiting teardown from this session.")
                live_results.write(
                    session_path,
                    {
                        **identity,
                        "source_sha": source,
                        "estate": estate,
                        "demo_verdict": demo_verdict,
                        "demo_note": demo_note,
                    },
                )
                save(manifest, source, DEMO, verdicts)
            else:
                paired = (
                    bool(source and estate)
                    and source == session.get("source_sha")
                    and estate == session.get("estate")
                    and all(session.get(key) == value for key, value in identity.items())
                )
                verdicts = teardown_observations(progress, status, paired=paired)
                if paired and TEARDOWN[0] in verdicts and session.get("demo_verdict") == "pass":
                    teardown, note = verdicts[TEARDOWN[0]]
                    verdicts[COMBINED] = (teardown, f"{session['demo_note']} {note}")
                save(manifest, source, DOWN, verdicts)
                if paired and status == 0:
                    session_path.unlink(missing_ok=True)
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            # The manifest is supplementary. A recorder error cannot skip cleanup or
            # replace the estate command's exit status.
            print(f"demo evidence could not be recorded: {type(error).__name__}", file=sys.stderr)
        return 128 - status if status < 0 else status


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("demo", "down"))
    parser.add_argument("--live-results", required=True, type=Path)
    parser.add_argument("--launch-marker", required=True, type=Path)
    args = parser.parse_args()
    return run(args.command, args.live_results, args.launch_marker)


if __name__ == "__main__":
    sys.exit(main())
