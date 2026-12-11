"""Check README links, the AI-assisted build statement and the GIF length (story 7.7).

Usage: uv run python scripts/check_readme_links.py [--offline]

Relative links must be committed files. External links must answer with a
status below 400 unless --offline. A GIF or video linked from the README must
exist and, when ffprobe is installed, run under 90 seconds.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)\)")
FENCE = re.compile(r"^```.*?^```", re.DOTALL | re.MULTILINE)
MAX_SECONDS = 90.0
MEDIA = (".gif", ".mp4", ".webm")


def external_ok(url: str) -> str | None:
    """Return None when the URL resolves, else the reason it does not."""
    for method in ("HEAD", "GET"):
        req = urllib.request.Request(url, method=method, headers={"User-Agent": "link-check"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                if resp.status < 400:
                    return None
        except urllib.error.HTTPError as err:
            if method == "GET":
                return f"HTTP {err.code}"
        except OSError as err:
            if method == "GET":
                return str(err)
    return "no response"


def duration(path: Path) -> float | None:
    if shutil.which("ffprobe") is None:
        return None
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    return float(out)


def main(argv: list[str]) -> int:
    offline = "--offline" in argv
    text = (ROOT / "README.md").read_text()
    opening = text[: text.index("\n## ")]
    problems: list[str] = []

    for need in ("AI-assisted", "Claude Code", "BMad"):
        if need not in opening:
            problems.append(f"opening does not mention {need!r}")

    for target in LINK.findall(FENCE.sub("", text)):
        if re.match(r"https?://", target):
            if not offline and (why := external_ok(target)):
                problems.append(f"{target}: {why}")
        elif not re.match(r"[a-z][a-z0-9+.-]*:", target):
            path = ROOT / target.split("#")[0]
            if not path.is_file():
                problems.append(f"{target}: not a committed file")
            elif path.suffix in MEDIA:
                secs = duration(path)
                if secs is None:
                    print(f"note: ffprobe not installed, cannot time {target}")
                elif secs >= MAX_SECONDS:
                    problems.append(f"{target}: {secs:.1f}s is not under {MAX_SECONDS:.0f}s")
                else:
                    print(f"{target}: {secs:.1f}s")

    if not any(t.lower().endswith(MEDIA) for t in LINK.findall(text)):
        print("note: no GIF linked from the README yet (add it at story 7.7)")
    if "/pull/" not in text:
        print("note: no example PR link in the README yet (add it at story 7.7)")

    for p in problems:
        print(f"FAIL {p}")
    print("ok" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
