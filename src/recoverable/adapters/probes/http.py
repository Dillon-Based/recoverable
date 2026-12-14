"""Continuously probe an HTTP endpoint on a one-second cadence."""

import json
import time
import uuid
from collections.abc import Callable
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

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
        request = Request(  # noqa: S310 - the target is the estate's own endpoint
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


def _catalog_request_child(connection, target, spec):
    """Execute one request in an isolated process that can be stopped at its deadline."""
    try:
        headers = {"x-recoverable-synthetic": "true"}
        data = None
        if spec["method"] == "POST":
            data = json.dumps(SYNTHETIC_PAYMENT).encode()
            headers.update({"Content-Type": "application/json", "Idempotency-Key": f"synthetic-{uuid.uuid4()}"})
        request = Request(target, data=data, method=spec["method"], headers=headers)  # noqa: S310 - the target is the estate's own endpoint
        try:
            with build_opener(NoRedirect()).open(request, timeout=spec["timeout_s"]) as response:
                status = response.status
        except HTTPError as exc:
            status = exc.code
            exc.close()
        except (URLError, HTTPException, OSError, ValueError):
            status = None
        connection.send(("result", status))
    except BaseException as exc:  # noqa: BLE001 - the parent must hear of any failure before the pipe closes
        connection.send(("error", f"{type(exc).__name__}: {exc}"))
    finally:
        connection.close()


def catalog_probe_once(target, spec):
    """Return (ok, status), enforcing a total deadline with bounded resources."""
    import multiprocessing

    ctx = multiprocessing.get_context("spawn")
    receive, send = ctx.Pipe(duplex=False)
    process = ctx.Process(target=_catalog_request_child, args=(send, target, spec))
    started = time.monotonic()
    try:
        process.start()
        send.close()
        remaining = max(0.0, spec["timeout_s"] - (time.monotonic() - started))
        if not receive.poll(remaining):
            return False, None
        try:
            kind, value = receive.recv()
        except EOFError as exc:
            raise RuntimeError("probe request worker exited unexpectedly") from exc
        if kind == "error":
            raise RuntimeError(f"probe request worker failed: {value}")
        if time.monotonic() - started > spec["timeout_s"]:
            return False, None
        return value in spec["expect_status"], value
    finally:
        send.close()
        receive.close()
        if process.pid is not None:
            if process.is_alive():
                process.terminate()
            process.join()
            process.close()


def _wait_on_stop(stop, seconds):
    return stop.wait(seconds)


def run_catalog_probes(
    base_url,
    catalog,
    *,
    duration=None,
    report=None,
    retain=True,
    probe=catalog_probe_once,
    clock=time.monotonic,
    wait=_wait_on_stop,
):
    """Run each validated service independently; return evidence-shaped timelines.

    Set retain=False for an indefinite streaming consumer. The report callback receives
    the service ID and observation and is serialized across service workers. `clock`
    and `wait(stop, seconds)` (True once `stop` is set) drive the schedule; tests pass
    fakes so the cadence does not depend on the wall clock.
    """
    from threading import Event, Lock, Thread
    from urllib.parse import urlsplit

    from recoverable.core.catalog import validate_catalog

    errors = validate_catalog(catalog)
    if errors:
        raise ValueError("invalid catalog: " + "; ".join(errors))
    parsed = urlsplit(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("base URL must be an HTTP or HTTPS URL")
    if duration is not None and duration <= 0:
        raise ValueError("duration must be positive")
    origin = f"{parsed.scheme}://{parsed.netloc}"
    timelines = {service: [] for service in catalog["services"]}
    stop = Event()
    lock = Lock()
    failures = []
    start = clock()

    def worker(service, spec):
        try:
            next_start = start
            while not stop.is_set():
                now = clock()
                if duration is not None and now - start >= duration:
                    break
                if wait(stop, max(0.0, next_start - now)):
                    break
                started = clock()
                if duration is not None and started - start >= duration:
                    break
                ok, status = probe(origin + spec["path"], spec)
                observation = {"offset_s": max(0.0, started - start), "ok": ok, "status": status}
                with lock:
                    if retain:
                        timelines[service].append(observation)
                    if report is not None:
                        report(service, observation)
                next_start = max(next_start + 1.0, clock())
        except BaseException as exc:  # noqa: BLE001 - handed to the main thread, which stops the run
            with lock:
                failures.append(exc)
            stop.set()

    workers = [Thread(target=worker, args=(service, value["probe"])) for service, value in catalog["services"].items()]
    try:
        for thread in workers:
            thread.start()
        for thread in workers:
            thread.join()
    finally:
        stop.set()
        for thread in workers:
            if thread.ident is not None:
                thread.join()
    if failures:
        raise failures[0]
    return timelines
