"""Continuously probe an HTTP endpoint on a one-second cadence."""
from collections.abc import Callable
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def probe_once(target: str, timeout: float = 1.0) -> tuple[bool, str]:
    try:
        with build_opener(NoRedirect()).open(target, timeout=timeout) as response:
            status = response.status
            return 200 <= status < 300, f"HTTP {status}"
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        return False, str(exc)


def run_probe(
    target: str,
    *,
    probe: Callable[[str], tuple[bool, str]] = probe_once,
    report: Callable[[str], None] = print,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    next_request = clock()
    while True:
        ok, detail = probe(target)
        report(f"{'SUCCESS' if ok else 'FAILURE'} {target}: {detail}")
        next_request += 1.0
        # Avoid bursts when a request takes longer than the interval.
        now = clock()
        if next_request < now:
            next_request = now
        sleep(max(0.0, next_request - now))
