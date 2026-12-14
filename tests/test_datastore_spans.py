"""Datastore client spans carry peer addresses that Discovery resolves (story 1.9 AC-2).

`test_tracing.py` covers the `peer()` helper and HTTP spans. This runs the code that really
emits the redis and postgres client spans (`RedisCache`, `postgres_daily_total`,
`PostgresStore`), configured with the addresses the estate publishes as `data_peer_components`,
and feeds the exported spans through `core.graph.observe`: each service-to-datastore call must
come out as an edge to the owning Component, and none may land in `unmapped_peers`.

`redis` and `psycopg` are runtime dependencies of the demo estate, not of this package, so
minimal stand-ins are installed for the import; the spans come from the real sample-app code.
"""

from __future__ import annotations

import sys
from datetime import timedelta
from types import ModuleType, SimpleNamespace
from urllib.parse import urlsplit

import pytest

from recoverable.adapters.terraform import read_plan
from recoverable.core.graph import observe
from recoverable.core.model.graph import Span
from tests.conftest import FIXED_AS_OF
from tests.support.sample_app import load

pytestmark = pytest.mark.p1

pytest.importorskip("opentelemetry.sdk")
telemetry = load("telemetry")
payments_svc = load("payments_svc")
ledger_svc = load("ledger_svc")

KINDS = {"CLIENT": "client", "SERVER": "server"}


@pytest.fixture
def peers(repo_root):
    """The `data_peer_components` table of the hand-written discovery plan: address -> Component."""
    snapshot = read_plan(repo_root / "tests/fixtures/discovery/plan.json")
    return snapshot, {p.component: p.address for p in snapshot.peers}


@pytest.fixture
def exporter(monkeypatch):
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    memory = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(memory))
    monkeypatch.setattr(trace, "get_tracer", provider.get_tracer)
    return memory


@pytest.fixture
def fake_clients(monkeypatch):
    """Install stand-ins for `redis` and `psycopg` so the real datastore wrappers can run."""
    redis = ModuleType("redis")
    redis.RedisError = type("RedisError", (Exception,), {})

    class Result:
        description = (("x",),)

        def fetchone(self):
            return (0,)

        def fetchall(self):
            return []

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, *args, **kwargs):
            return Result()

    def conninfo_to_dict(dsn):
        parsed = urlsplit(dsn)  # the URI form the `database_url` parameter holds
        return {k: v for k, v in (("host", parsed.hostname), ("port", parsed.port)) if v}

    psycopg = ModuleType("psycopg")
    psycopg.Error = type("Error", (Exception,), {})
    psycopg.connect = lambda *args, **kwargs: Connection()
    conninfo = ModuleType("psycopg.conninfo")
    conninfo.conninfo_to_dict = conninfo_to_dict
    psycopg.conninfo = conninfo
    for name, module in (("redis", redis), ("psycopg", psycopg), ("psycopg.conninfo", conninfo)):
        monkeypatch.setitem(sys.modules, name, module)


def _redis_client(host: str, port: int = 6379):
    class Client:
        connection_pool = SimpleNamespace(connection_kwargs={"host": host, "port": port})

        def get(self, key):
            return None

    return Client()


def _client_spans(exporter, service: str) -> list[Span]:
    spans = []
    for finished in exporter.get_finished_spans():
        kind = KINDS.get(finished.kind.name)
        if kind != "client":
            continue
        attributes = dict(finished.attributes)
        spans.append(
            Span(
                trace_id=f"{finished.context.trace_id:032x}",
                span_id=f"{finished.context.span_id:016x}",
                parent_span_id=None,
                kind="client",
                service=service,
                peer=attributes.get("server.address"),
                start=FIXED_AS_OF,
            )
        )
    return spans


def _edges(snapshot, spans):
    observed = observe(spans, snapshot, FIXED_AS_OF, timedelta(minutes=5))
    return {(e.source, e.target) for e in observed.edges}, [(u.source, u.peer) for u in observed.unmapped_peers]


def test_redis_client_span_peer_resolves_to_redis(peers, exporter, fake_clients) -> None:
    snapshot, addresses = peers
    cache = payments_svc.RedisCache(_redis_client(addresses["redis"]))

    cache.get("key")

    [span] = exporter.get_finished_spans()
    assert span.kind.name == "CLIENT"
    assert dict(span.attributes) == {
        "db.system.name": "redis",
        "server.address": addresses["redis"],
        "server.port": 6379,
    }
    edges, unmapped = _edges(snapshot, _client_spans(exporter, "payments-svc"))
    assert edges == {("payments-svc", "redis")} and unmapped == []


def test_postgres_client_spans_resolve_to_postgres_from_both_services(peers, exporter, fake_clients) -> None:
    snapshot, addresses = peers
    dsn = f"postgresql://recoverable:secret-password@{addresses['postgres']}:5432/recoverable"

    payments_svc.postgres_daily_total(dsn)("acct-a")  # payments-svc's daily-limit read: the planted coupling
    payments = _client_spans(exporter, "payments-svc")
    exporter.clear()
    ledger_svc.PostgresStore(dsn).pending()
    ledger = _client_spans(exporter, "ledger-svc")

    for spans in (payments, ledger):
        [span] = spans
        assert span.peer == addresses["postgres"]
    assert "secret-password" not in str([s.model_dump() for s in payments + ledger])
    edges, unmapped = _edges(snapshot, payments + ledger)
    assert edges == {("payments-svc", "postgres"), ("ledger-svc", "postgres")} and unmapped == []


def test_a_datastore_span_for_an_address_outside_the_table_is_unmapped(peers, exporter, fake_clients) -> None:
    """The check can fail: a span whose peer is not in data_peer_components resolves to nothing."""
    snapshot, _ = peers

    payments_svc.RedisCache(_redis_client("some-other-host.example")).get("key")

    edges, unmapped = _edges(snapshot, _client_spans(exporter, "payments-svc"))
    assert edges == set() and unmapped == [("payments-svc", "some-other-host.example")]
