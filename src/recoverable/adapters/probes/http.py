"""Continuously probe an HTTP endpoint on a one-second cadence."""
from collections.abc import Callable
from http.client import HTTPException
import json
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
import uuid

# 1 cent between accounts the `synthetic-` prefix marks as Probe traffic.
SYNTHETIC_PAYMENT = {
    "from_account": "synthetic-payer",
    "to_account": "synthetic-payee",
    "amount_cents": 1,
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _send(request: str | Request, timeout: float) -> tuple[bool, str]:
    with build_opener(NoRedirect()).open(request, timeout=timeout) as response:
        status = response.status
        return 200 <= status < 300, f"HTTP {status}"


def probe_once(target: str, timeout: float = 1.0) -> tuple[bool, str]:
    try:
        return _send(target, timeout)
    except (HTTPError, URLError, HTTPException, OSError, ValueError) as exc:
        return False, str(exc)


def payment_probe_once(target: str, timeout: float = 1.0) -> tuple[bool, str]:
    """POST one synthetic payment under a new Idempotency-Key."""
    try:
        request = Request(
            target,
            data=json.dumps(SYNTHETIC_PAYMENT).encode(),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Idempotency-Key": f"synthetic-{uuid.uuid4()}",
                "x-recoverable-synthetic": "true",
            },
        )
        return _send(request, timeout)
    except (HTTPError, URLError, HTTPException, OSError, ValueError) as exc:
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
