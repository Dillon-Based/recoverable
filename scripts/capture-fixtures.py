"""Validate, scrub and publish a captured fixture corpus; no AWS access here."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.fixture_scrubber import REDACTED, scrub_terraform_json
from tests.support.repo_guards import fixture_leaks

OUTPUTS = {
    "estate": "estate/plan.json",
    "untagged": "estate/untagged-plan.json",
    "state": "estate/state.json",
    "trace": "estate/trace.json",
}


def publish(source: Path, destination: Path) -> None:
    documents = {name: json.loads((source / f"{name}.json").read_bytes()) for name in OUTPUTS}
    plan = documents["estate"]
    plan.pop("prior_state", None)
    documents["untagged"].pop("prior_state", None)

    # The card-network mode is a public switch, not a credential. Terraform
    # marks all SSM values sensitive; redact this specific setting in place so
    # the ubiquitous word "ok" does not corrupt unrelated keys and strings.
    def redact_public_mode(node):
        if isinstance(node, dict):
            if (
                node.get("name") == "/recoverable/card-network/mode"
                and node.get("type") == "String"
                and node.get("value") in ("ok", "fail")
            ):
                node["value"] = REDACTED
            for child in node.values():
                redact_public_mode(child)
        elif isinstance(node, list):
            for child in node:
                redact_public_mode(child)

    redact_public_mode(documents)
    if not documents["state"].get("resources"):
        raise ValueError("deployed state has no resources")
    if not documents["trace"].get("resourceSpans"):
        raise ValueError("trace object has no OTLP resourceSpans")
    cleaned = scrub_terraform_json(documents)
    # Hard-linked backups make rollback independent of free data space.
    # Keep backups for recovery if external permission changes prevent rollback.
    stage = Path(tempfile.mkdtemp(prefix=".fixture-stage-", dir=destination.parent))
    keep_stage = False
    try:
        for name, relative in OUTPUTS.items():
            target = stage / "new" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(canonical_json_bytes(cleaned[name]))
        leaks = fixture_leaks(stage / "new")
        if leaks:
            raise ValueError("fixture scan failed: " + "; ".join(leaks))
        targets = []
        for relative in OUTPUTS.values():
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            backup = stage / "backup" / relative
            backup.parent.mkdir(parents=True, exist_ok=True)
            existed = target.exists()
            if existed:
                os.link(target, backup)
            targets.append((relative, target, backup, existed))
        replaced = []
        try:
            for relative, target, backup, existed in targets:
                os.replace(stage / "new" / relative, target)
                replaced.append((target, backup, existed))
        except BaseException as publish_error:
            failures = []
            for target, backup, existed in reversed(replaced):
                try:
                    if existed:
                        os.replace(backup, target)
                    else:
                        target.unlink(missing_ok=True)
                except OSError:
                    failures.append(str(target))
            if failures:
                keep_stage = True
                raise OSError(
                    f"publication failed; manual recovery required from {stage}; "
                    f"could not restore: {', '.join(failures)}"
                ) from publish_error
            raise
    finally:
        if not keep_stage:
            shutil.rmtree(stage)


def main() -> None:
    try:
        if sys.argv[1] == "select-trace":
            objects = json.loads(Path(sys.argv[2]).read_bytes()).get("Contents", [])
            keys = sorted(o["Key"] for o in objects if o.get("Key") and not o["Key"].endswith("/"))
            if not keys:
                raise ValueError("no OTLP JSON objects found; generate Probe traffic and retry")
            print(keys[-1])
        elif sys.argv[1] == "publish":
            publish(Path(sys.argv[2]), Path(sys.argv[3]))
        else:
            raise ValueError("unknown capture command")
    except (ValueError, OSError, KeyError, IndexError) as exc:
        print(f"fixture capture failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
