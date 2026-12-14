"""Offline contracts and operator-run trace export verification."""

import json
import re
import secrets
import subprocess
import time
import uuid

import pytest

from tests.builders import payment_request
from tests.support.sample_app import REPO_ROOT, load, running

telemetry = load("telemetry")
common = load("common")


@pytest.mark.covers("1.9:AC-2", "1.9:AC-3")
def test_peer_omits_url_secrets():
    assert telemetry.peer("http://user:password@db.example:5432/path?account=secret") == {
        "server.address": "db.example",
        "server.port": 5432,
    }


@pytest.mark.covers("1.9:AC-2", "1.9:AC-3")
def test_http_tracing_propagates_without_sensitive_attributes(monkeypatch):
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(trace, "get_tracer", provider.get_tracer)

    class Handler(common.JsonHandler):
        def do_GET(self):
            self.send_json(200, {})

    with running(Handler) as url:
        assert common.HttpClient().request("GET", url + "/secret?token=password")[0] == 200
    spans = exporter.get_finished_spans()
    client = next(s for s in spans if s.kind == telemetry.SpanKind.CLIENT)
    server = next(s for s in spans if s.kind == telemetry.SpanKind.SERVER)
    assert server.parent.span_id == client.context.span_id
    assert server.context.trace_id == client.context.trace_id
    assert "secret" not in str([(s.name, dict(s.attributes)) for s in spans])
    assert "password" not in str([(s.name, dict(s.attributes)) for s in spans])


@pytest.mark.covers("1.9:AC-3")
def test_unavailable_collector_does_not_change_request(monkeypatch, closed_port_url):
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider()
    provider.add_span_processor(
        BatchSpanProcessor(
            OTLPSpanExporter(endpoint=closed_port_url() + "/v1/traces", timeout=0.2),
            schedule_delay_millis=100,
            export_timeout_millis=500,
        )
    )
    monkeypatch.setattr(trace, "get_tracer", provider.get_tracer)

    class Handler(common.JsonHandler):
        def do_GET(self):
            self.send_json(200, {"business": "ok"})

    try:
        with running(Handler) as url:
            assert common.HttpClient().request("GET", url) == (200, {"business": "ok"})
        provider.force_flush(timeout_millis=3000)
    finally:
        provider.shutdown()


def _peer_addresses(output):
    return {item["component"]: item["address"] for item in json.loads(output)}


def _trace_key(key):
    return bool(re.fullmatch(r"traces/year=\d{4}/month=\d{2}/day=\d{2}/hour=\d{2}/minute=\d{2}/.+", key))


@pytest.mark.covers("1.9:AC-1")
def test_live_input_shapes():
    # terraform output -json NAME emits the value itself, not an output envelope.
    peers = '[{"address":"db.example","component":"postgres"},{"address":"cache.example","component":"redis"}]'
    assert _peer_addresses(peers) == {"postgres": "db.example", "redis": "cache.example"}
    assert _trace_key("traces/year=2026/month=12/day=08/hour=12/minute=34/trace.json")
    assert not _trace_key("traces/2026/12/08/trace.json")


@pytest.mark.covers("1.9:AC-1", "1.9:AC-4")
def test_terraform_trace_configuration():
    tracing = (REPO_ROOT / "infra/estate/tracing.tf").read_text()
    assert "force_destroy = true" in tracing
    assert '"s3:PutObject"' in tracing and "${aws_s3_bucket.traces.arn}/*" in tracing
    assert '"127.0.0.1:4318"' in tracing and '"otlp_json"' in tracing
    assert 's3_partition_timezone = "UTC"' in tracing
    assert 's3_partition_format = "year=%Y/month=%m/day=%d/hour=%H/minute=%M"' in tracing
    assert all(
        f"aws_iam_role.{role}_task.name" in tracing for role in ("api", "payments_svc", "ledger_svc", "card_network")
    )
    assert (
        sum(
            (REPO_ROOT / f"infra/estate/{name}").read_text().count("merge(local.collector,")
            for name in ("main.tf", "payments.tf")
        )
        == 4
    )


def _missing_evidence(by_service, peers):
    """The services, data store addresses and calls the exported spans do not show yet."""
    missing = [s for s in ("api", "payments-svc", "ledger-svc", "card-network") if s not in by_service]
    for service, component in (("payments-svc", "postgres"), ("payments-svc", "redis"), ("ledger-svc", "postgres")):
        addresses = [
            a.get("value", {}).get("stringValue")
            for span in by_service.get(service, [])
            for a in span.get("attributes", [])
            if a["key"] == "server.address"
        ]
        if peers[component] not in addresses:
            missing.append((service, component))
    for source, destination in (
        ("api", "payments-svc"),
        ("api", "ledger-svc"),
        ("payments-svc", "ledger-svc"),
        ("payments-svc", "card-network"),
    ):
        clients = {
            (span.get("traceId"), span.get("spanId"))
            for span in by_service.get(source, [])
            if span.get("kind") in (3, "SPAN_KIND_CLIENT")
        }
        if not any(
            (span.get("traceId"), span.get("parentSpanId")) in clients
            for span in by_service.get(destination, [])
            if span.get("kind") in (2, "SPAN_KIND_SERVER")
        ):
            missing.append((source, destination))
    return missing


def _traceparent() -> tuple[str, str]:
    """A fresh W3C trace context: (trace id, `traceparent` header value)."""
    trace_id = secrets.token_hex(16)
    return trace_id, f"00-{trace_id}-{secrets.token_hex(8)}-01"


def _new_trace_objects(s3, bucket, since, seen):
    """Yield (key, payload) for each object under traces/ written since `since`, once each."""
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="traces/"):
        for item in page.get("Contents", []):
            if item["Key"] in seen or item["LastModified"].timestamp() < int(since):
                continue
            seen.add(item["Key"])
            yield item["Key"], json.loads(s3.get_object(Bucket=bucket, Key=item["Key"])["Body"].read())


def _spans_by_service(payload, trace_ids):
    """The payload's spans grouped by `service.name`, keeping only spans of `trace_ids`."""
    found = {}
    for resource in payload.get("resourceSpans", []):
        attrs = {a["key"]: a["value"].get("stringValue") for a in resource["resource"].get("attributes", [])}
        spans = [
            span
            for scope in resource.get("scopeSpans", [])
            for span in scope.get("spans", [])
            if span.get("traceId", "").lower() in trace_ids
        ]
        if spans:
            found.setdefault(attrs.get("service.name"), []).extend(spans)
    return found


def test_spans_of_other_traces_are_ignored():
    ours, theirs = "a" * 32, "b" * 32

    def resource(service, *trace_ids):
        return {
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": service}}]},
            "scopeSpans": [{"spans": [{"traceId": t, "spanId": f"{n:016x}"} for n, t in enumerate(trace_ids)]}],
        }

    payload = {"resourceSpans": [resource("api", ours, theirs), resource("ledger-svc", theirs)]}

    assert _spans_by_service(payload, {ours}) == {"api": [{"traceId": ours, "spanId": f"{0:016x}"}]}


def test_a_traceparent_is_a_fresh_w3c_header():
    trace_id, header = _traceparent()

    assert re.fullmatch(r"00-[0-9a-f]{32}-[0-9a-f]{16}-01", header) and header.split("-")[1] == trace_id
    assert _traceparent()[0] != trace_id


@pytest.fixture(scope="module")
def live_trace_run():
    """Send payment and balance traffic under this module's own trace ids and collect the
    exported spans of those traces only, until every expected edge shows or 90 s pass.

    Other live tests send the same traffic to the same bucket; filtering by trace id keeps
    their late uploads from satisfying these checks."""
    import boto3

    from tests.test_sample_payments import _deployed_api_url, call

    def output(name):
        return subprocess.run(
            ["terraform", f"-chdir={REPO_ROOT / 'infra/estate'}", "output", "-json", name],
            check=True,
            capture_output=True,
            text=True,
        ).stdout

    bucket = json.loads(output("trace_bucket_name"))
    peers = _peer_addresses(output("data_peer_components"))
    s3 = boto3.client("s3", region_name="us-east-1")
    start = time.time()
    url = _deployed_api_url()
    seen, keys, trace_ids, by_service, responses = set(), [], set(), {}, []
    missing = _missing_evidence(by_service, peers)
    while missing and time.time() - start < 90:
        payment_trace, payment_parent = _traceparent()
        balance_trace, balance_parent = _traceparent()
        trace_ids |= {payment_trace, balance_trace}
        body = payment_request("synthetic-trace-a", "synthetic-trace-b", 1)
        responses.append(
            (
                "POST /payments",
                call(
                    url + "/payments",
                    "POST",
                    body,
                    str(uuid.uuid4()),
                    synthetic="true",
                    headers={"traceparent": payment_parent},
                )[0],
            )
        )
        responses.append(
            (
                "GET /balance",
                call(url + "/balance?account=synthetic-trace-a", headers={"traceparent": balance_parent})[0],
            )
        )
        for key, payload in _new_trace_objects(s3, bucket, start, seen):
            keys.append(key)
            for service, spans in _spans_by_service(payload, trace_ids).items():
                by_service.setdefault(service, []).extend(spans)
        missing = _missing_evidence(by_service, peers)
    return {"keys": keys, "missing": missing, "responses": responses}


@pytest.mark.live
@pytest.mark.p1
@pytest.mark.timeout(120)
@pytest.mark.covers("1.9:AC-1")
def test_live_exported_trace_edges(live_trace_run):
    failed = [(request, status) for request, status in live_trace_run["responses"] if status not in (200, 201, 202)]
    assert live_trace_run["missing"] == [], f"requests that failed while collecting: {failed}"


@pytest.mark.live
@pytest.mark.p1
@pytest.mark.timeout(120)
def test_live_trace_objects_use_the_partitioned_key_format(live_trace_run):
    assert live_trace_run["keys"], "no trace object was exported during the run"
    assert [key for key in live_trace_run["keys"] if not _trace_key(key)] == []


@pytest.mark.live
@pytest.mark.p1
@pytest.mark.timeout(120)
def test_live_traced_requests_succeed(live_trace_run):
    assert live_trace_run["responses"]
    assert [
        (r, s) for r, s in live_trace_run["responses"] if s not in ((201, 202) if r.startswith("POST") else (200,))
    ] == []
