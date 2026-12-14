"""The catalog Probe source over an injected probe function."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from recoverable.adapters.clock import SystemClock
from recoverable.adapters.probes.source import CatalogProbeSource
from recoverable.core.experiment import ProbeSample
from tests import builders

pytestmark = pytest.mark.p1

CATALOG = builders.catalog(
    builders.business_service(
        "make-a-payment", probe=builders.probe(method="POST", path="/payments", expect_status=(201,))
    )
)


def test_probes_the_service_path_on_the_origin():
    seen = []

    def probe(url, spec):
        seen.append((url, spec.method))
        return False, 503

    sample = CatalogProbeSource("http://lb/", CATALOG, probe).probe("make-a-payment")
    assert sample == ProbeSample(ok=False, status=503)
    assert seen == [("http://lb/payments", "POST")]


def test_system_clock_is_aware_utc():
    now = SystemClock().now()
    assert now.utcoffset().total_seconds() == 0


def test_real_catalog_probe_against_a_local_server():
    status = {"code": 201}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_response(status["code"])
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        source = CatalogProbeSource(f"http://127.0.0.1:{server.server_port}", CATALOG)
        assert source.probe("make-a-payment") == ProbeSample(ok=True, status=201)
        status["code"] = 503
        assert source.probe("make-a-payment") == ProbeSample(ok=False, status=503)
    finally:
        server.shutdown()
