"""Fail when the tests that ran differ from the tests pytest discovers.

Usage: uv run python scripts/reconcile_test_counts.py <junit.xml> <marker-expression>

A suite that quietly stops collecting most of itself passes faster, not louder.
This compares the JUnit report against a fresh `--collect-only` for the same
marker expression and fails on any difference, or on zero tests.
"""

from __future__ import annotations

import subprocess
import sys
import xml.etree.ElementTree as ET


def discovered(marker_expr: str) -> int:
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:xdist", "-m", marker_expr],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return sum(1 for line in out.splitlines() if "::" in line)


def executed(junit_path: str) -> int:
    root = ET.parse(junit_path).getroot()  # noqa: S314 - the JUnit file pytest just wrote
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    return sum(int(suite.get("tests", "0")) for suite in suites)


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    junit_path, marker_expr = sys.argv[1], sys.argv[2]
    found, ran = discovered(marker_expr), executed(junit_path)
    print(f"discovered={found} executed={ran} marker={marker_expr!r}")
    if ran == 0:
        print("::error::no tests executed", file=sys.stderr)
        return 1
    if found != ran:
        print(f"::error::executed {ran} tests but discovered {found}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
