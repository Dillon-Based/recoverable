"""Offline contracts and operator-run trace export verification."""
import json
import re
import subprocess
import time
import uuid

import pytest

from tests.support.sample_app import REPO_ROOT, load, running

telemetry = load("telemetry")
common = load("common")


@pytest.mark.covers("1.9:AC-2", "1.9:AC-3")
def test_peer_omits_url_secrets():
    assert telemetry.peer("http://user:password@db.example:5432/path?account=secret") == {
        "server.address": "db.example", "server.port": 5432,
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
def test_unavailable_collector_does_not_change_request(monkeypatch):
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from tests.support.sample_app import closed_port_url

    provider = TracerProvider()
    provider.add_span_processor(BatchSpanProcessor(
        OTLPSpanExporter(endpoint=closed_port_url() + "/v1/traces", timeout=0.2),
        schedule_delay_millis=100, export_timeout_millis=500,
    ))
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
    assert 'force_destroy = true' in tracing
    assert '"s3:PutObject"' in tracing and '${aws_s3_bucket.traces.arn}/*' in tracing
    assert '"127.0.0.1:4318"' in tracing and '"otlp_json"' in tracing
    assert 's3_partition_timezone = "UTC"' in tracing
    assert 's3_partition_format = "year=%Y/month=%m/day=%d/hour=%H/minute=%M"' in tracing
    assert all(f'aws_iam_role.{role}_task.name' in tracing for role in ('api', 'payments_svc', 'ledger_svc', 'card_network'))
    assert sum((REPO_ROOT / f'infra/estate/{name}').read_text().count('merge(local.collector,') for name in ('main.tf', 'payments.tf')) == 4


def _missing_evidence(by_service, peers):
    """The services, data store addresses and calls the exported spans do not show yet."""
    missing = [s for s in ("api", "payments-svc", "ledger-svc", "card-network") if s not in by_service]
    for service, component in (("payments-svc", "postgres"), ("payments-svc", "redis"), ("ledger-svc", "postgres")):
        addresses = [a.get("value", {}).get("stringValue") for span in by_service.get(service, [])
                     for a in span.get("attributes", []) if a["key"] == "server.address"]
        if peers[component] not in addresses:
            missing.append((service, component))
    for source, destination in (("api", "payments-svc"), ("api", "ledger-svc"),
                                ("payments-svc", "ledger-svc"), ("payments-svc", "card-network")):
        clients = {(span.get("traceId"), span.get("spanId")) for span in by_service.get(source, [])
                   if span.get("kind") in (3, "SPAN_KIND_CLIENT")}
        if not any((span.get("traceId"), span.get("parentSpanId")) in clients
                   for span in by_service.get(destination, []) if span.get("kind") in (2, "SPAN_KIND_SERVER")):
            missing.append((source, destination))
    return missing


@pytest.mark.live
@pytest.mark.p1
@pytest.mark.timeout(120)
@pytest.mark.covers("1.9:AC-1")
def test_live_exported_trace_edges():
    import boto3
    from tests.test_sample_payments import _deployed_api_url, call

    def output(name):
        return subprocess.run(["terraform", f"-chdir={REPO_ROOT / 'infra/estate'}", "output", "-json", name], check=True, capture_output=True, text=True).stdout

    bucket = json.loads(output("trace_bucket_name"))
    peers = _peer_addresses(output("data_peer_components"))
    s3 = boto3.client("s3", region_name="us-east-1")
    start = time.time()
    url = _deployed_api_url()
    seen, by_service = set(), {}
    missing = _missing_evidence(by_service, peers)
    # Each pass sends traffic and reads what has been exported, until every edge shows.
    while missing and time.time() - start < 90:
        key = str(uuid.uuid4())
        body = {"from_account": "synthetic-trace-a", "to_account": "synthetic-trace-b", "amount_cents": 1}
        status, _ = call(url + "/payments", "POST", body, key, synthetic="true")
        assert status in (201, 202)
        assert call(url + "/balance?account=synthetic-trace-a")[0] == 200
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="traces/"):
            for item in page.get("Contents", []):
                if item["Key"] in seen or item["LastModified"].timestamp() < int(start):
                    continue
                seen.add(item["Key"])
                assert _trace_key(item["Key"])
                payload = json.loads(s3.get_object(Bucket=bucket, Key=item["Key"])["Body"].read())
                for resource in payload.get("resourceSpans", []):
                    attrs = {a["key"]: a["value"].get("stringValue") for a in resource["resource"].get("attributes", [])}
                    spans = [span for scope in resource.get("scopeSpans", []) for span in scope.get("spans", [])]
                    by_service.setdefault(attrs.get("service.name"), []).extend(spans)
        missing = _missing_evidence(by_service, peers)
    assert missing == []
