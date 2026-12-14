"""Run Conftest over the Policies folder and read its findings (AD-3, AD-8).

Severity comes from each rule's own result, never from Conftest's exit code, which only says whether a rule denied.
The `change-risk-tier` Policy reports through `deny` too (Conftest queries only `deny`, `violation` and `warn`);
its results are taken out before the Policy Findings are read and returned beside them (AD-11).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from recoverable.core.policy_input import CHANGE_RISK_TIER, PolicyFinding, PolicyResults, TierResult, to_bytes

_REQUIRED = ("policy_id", "version", "severity")
_TIERS = ("low", "medium", "high")


class ConftestError(ValueError):
    """Conftest is missing, cannot load the Policies, or printed something unusable."""


class ConftestMissing(ConftestError):
    """The `conftest` executable is not on PATH."""


def _tier(result: dict, metadata: dict) -> TierResult:
    version, tier, signals = metadata.get("version"), metadata.get("tier"), metadata.get("signals")
    if not isinstance(version, str) or not version or tier not in _TIERS or not isinstance(signals, list):
        raise ConftestError(
            f"a {CHANGE_RISK_TIER} result lacks a version, a tier of {'|'.join(_TIERS)} or signals: {result!r}"
        )
    for signal in signals:
        if not (
            isinstance(signal, dict) and all(isinstance(signal.get(k), str) and signal[k] for k in ("id", "message"))
        ):
            raise ConftestError(f"a {CHANGE_RISK_TIER} signal lacks an id or a message: {signal!r}")
    ordered = sorted(signals, key=lambda s: (s["id"], s["message"]))
    return TierResult(version, tier, tuple({"id": s["id"], "message": s["message"]} for s in ordered))


def _parse(stdout: str) -> PolicyResults:
    try:
        documents = json.loads(stdout)
    except ValueError as exc:
        raise ConftestError(f"conftest did not print JSON: {exc}") from None
    if not isinstance(documents, list):
        raise ConftestError("conftest output is not a list of results")
    findings = []
    tiers = []
    for document in documents:
        if not isinstance(document, dict):
            raise ConftestError("conftest output holds a result that is not an object")
        for result in (*(document.get("failures") or ()), *(document.get("warnings") or ())):
            metadata = result.get("metadata") if isinstance(result, dict) else None
            if isinstance(metadata, dict) and metadata.get("policy_id") == CHANGE_RISK_TIER:
                tiers.append(_tier(result, metadata))
                continue
            if not isinstance(metadata, dict) or not all(
                isinstance(metadata.get(key), str) and metadata[key] for key in _REQUIRED
            ):
                raise ConftestError(f"a result lacks {', '.join(_REQUIRED)}: {result!r}")
            message = result.get("msg")
            if not isinstance(message, str):
                raise ConftestError(f"a result has no message: {result!r}")
            findings.append(PolicyFinding(metadata["policy_id"], metadata["version"], metadata["severity"], message))
    return PolicyResults(tuple(sorted(findings, key=lambda f: (f.policy_id, f.message))), tuple(tiers))


def evaluate(input_bytes: bytes, policies: Path) -> PolicyResults:
    """The findings and tier results of every Policy under `policies` for this input; the exit code is ignored."""
    conftest = shutil.which("conftest")
    if conftest is None:
        raise ConftestMissing("conftest is not on PATH; install Conftest 0.71.1")
    if not policies.is_dir():
        raise ConftestError("not a directory of Policies")
    with tempfile.TemporaryDirectory() as scratch:
        source = Path(scratch) / "policy-input.json"
        source.write_bytes(input_bytes)
        try:
            run = subprocess.run(
                [conftest, "test", "--policy", str(policies), "--all-namespaces", "--output", "json", str(source)],
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError as exc:
            raise ConftestError(f"cannot run conftest: {exc}") from None
    if not run.stdout.strip():
        raise ConftestError(f"conftest printed nothing: {run.stderr.strip()}")
    return _parse(run.stdout)


@dataclass(frozen=True)
class ConftestEvaluator:
    """The production PolicyEvaluator: every Policy under `policies`, run by Conftest over the canonical input bytes (AD-5)."""

    policies: Path

    def __call__(self, policy_input: dict, /) -> PolicyResults:
        return evaluate(to_bytes(policy_input), self.policies)
