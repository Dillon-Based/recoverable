"""Small, bounded tracing layer; never records request or exception contents."""

from contextlib import contextmanager
from urllib.parse import urlsplit

try:
    from opentelemetry import propagate, trace
    from opentelemetry.trace import SpanKind
except ImportError:  # Local fixtures can run without the runtime dependencies.
    propagate = trace = SpanKind = None


def initialize(component):
    if trace is None:  # OpenTelemetry is not installed
        return
    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        provider = TracerProvider(resource=Resource.create({"service.name": component}))
        provider.add_span_processor(
            BatchSpanProcessor(
                OTLPSpanExporter(endpoint="http://127.0.0.1:4318/v1/traces", timeout=2),
                max_queue_size=1024,
                max_export_batch_size=256,
                schedule_delay_millis=1000,
                export_timeout_millis=2000,
            )
        )
        trace.set_tracer_provider(provider)
    except Exception:  # noqa: BLE001, S110 - telemetry must not prevent a service starting
        pass


@contextmanager
def span(name, kind, attributes=None, context=None):
    if trace is None:
        yield
        return
    tracer = trace.get_tracer("recoverable")
    with tracer.start_as_current_span(
        name,
        kind=kind,
        attributes=attributes or {},
        context=context,
        record_exception=False,
        set_status_on_exception=False,
    ):
        yield


def peer(url):
    parsed = urlsplit(url)
    result = {"server.address": parsed.hostname or ""}
    if parsed.port:
        result["server.port"] = parsed.port
    return result


def server_span(method, headers):
    return span(
        method,
        SpanKind.SERVER if SpanKind else None,
        {"http.request.method": method},
        propagate.extract(headers) if propagate else None,
    )


def client_span(method, url):
    return span(method, SpanKind.CLIENT if SpanKind else None, {"http.request.method": method, **peer(url)})


def dependency_span(system, address, port):
    return span(
        system,
        SpanKind.CLIENT if SpanKind else None,
        {"db.system.name": system, "server.address": address, "server.port": int(port)},
    )


def inject(headers):
    if propagate:
        propagate.inject(headers)
