"""Load and run the demo estate's services (sample-app/) in-process."""

from __future__ import annotations

import importlib
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Thread
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_APP = REPO_ROOT / "sample-app"


def load(module: str) -> ModuleType:
    """Import a sample-app module (`api`, `payments_svc`, `ledger_svc`, `common`).
    Only stdlib is imported at module level, so no runtime deps are needed."""
    if str(SAMPLE_APP) not in sys.path:
        sys.path.insert(0, str(SAMPLE_APP))
    return importlib.import_module(module)


@contextmanager
def running(handler_class: type) -> Iterator[str]:
    """Serve handler_class on an ephemeral localhost port; yield its base URL."""
    server = load("common").make_server(handler_class, host="127.0.0.1", port=0)
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


@contextmanager
def closed_port() -> Iterator[str]:
    """A localhost URL nothing listens on: an unreachable downstream.

    The socket stays bound (never listening) until the block exits, so a parallel
    test's server cannot take the port, while connects still get ECONNREFUSED.
    Tests use the `closed_port_url` fixture, which closes it at teardown."""
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        yield f"http://127.0.0.1:{sock.getsockname()[1]}"
