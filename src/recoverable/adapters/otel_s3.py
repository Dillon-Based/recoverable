"""Read OTLP JSON trace exports from a directory or an S3 bucket (AD-4, AD-15)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, ValidationError

from recoverable.core.model.graph import Span

_S3 = "s3://"
_KINDS: dict[int, Literal["server", "client"]] = {2: "server", 3: "client"}  # OTLP JSON writes SpanKind as a number
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_Id = Annotated[str, Field(min_length=1)]


class TraceSourceError(ValueError):
    """The traces cannot be read in full."""


class _Value(BaseModel):
    stringValue: str | None = None


class _Attribute(BaseModel):
    key: str
    value: _Value = _Value()


class _Span(BaseModel):
    traceId: _Id
    spanId: _Id
    parentSpanId: str = ""
    kind: Annotated[int, Field(strict=True)] = 0
    startTimeUnixNano: Annotated[int, Field(ge=0, lt=2**63)]  # a string in OTLP JSON
    attributes: list[_Attribute] = []


class _ScopeSpans(BaseModel):
    spans: list[_Span] = []


class _Resource(BaseModel):
    attributes: list[_Attribute] = []


class _ResourceSpans(BaseModel):
    resource: _Resource = _Resource()
    scopeSpans: list[_ScopeSpans] = []


class _Export(BaseModel):
    resourceSpans: list[_ResourceSpans]


def read_traces(source: str, since: datetime, client: Any = None) -> tuple[Span, ...]:
    """The spans of `source`: a directory of `*.json` files, searched recursively, or `s3://bucket/prefix`.

    From a bucket, only objects modified since `since` are read; `client` is a boto3 S3 client.
    Spans are not filtered by their own time. Raises OSError and TraceSourceError.
    """
    if source.startswith(_S3):
        return _from_bucket(source, since, client)
    root = Path(source)
    if not root.is_dir():
        raise TraceSourceError(f"not a directory or an {_S3} URL")

    def fail(error: OSError) -> None:
        raise error  # `walk` would otherwise skip a folder it cannot list

    paths = sorted(
        folder / name for folder, _, names in root.walk(on_error=fail) for name in names if name.endswith(".json")
    )
    return tuple(span for path in paths for span in _spans(path.read_bytes(), str(path)))


def _from_bucket(source: str, since: datetime, client: Any) -> tuple[Span, ...]:
    # Imported here so that other commands do not load the AWS SDK.
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError

    bucket, _, prefix = source.removeprefix(_S3).partition("/")
    if not bucket:
        raise TraceSourceError("names no bucket")
    since = since.replace(microsecond=0)  # S3 gives modification times in whole seconds
    spans: list[Span] = []
    try:
        client = client or boto3.client("s3")
        for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
            for item in page.get("Contents", ()):
                key = item["Key"]
                if item["LastModified"] < since or key.endswith("/"):  # a console "folder"
                    continue
                body = client.get_object(Bucket=bucket, Key=key)["Body"].read()
                spans.extend(_spans(body, f"{_S3}{bucket}/{key}"))
    except (BotoCoreError, ClientError) as exc:
        raise TraceSourceError(str(exc)) from None
    return tuple(spans)


def _spans(content: bytes, name: str) -> list[Span]:
    try:
        document = json.loads(content)
    except (ValueError, RecursionError) as exc:
        raise TraceSourceError(f"{name}: not JSON: {exc}") from None
    try:
        export = _Export.model_validate(document)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(map(str, first["loc"])) or "document"
        raise TraceSourceError(f"{name}: not an OTLP JSON trace export: {where}: {first['msg']}") from None
    spans = []
    for group in export.resourceSpans:
        # The name an OTel SDK gives a service that was not told its own.
        service = _text(group.resource.attributes, "service.name") or "unknown_service"
        for scope in group.scopeSpans:
            for span in scope.spans:
                spans.append(
                    Span(
                        trace_id=span.traceId,
                        span_id=span.spanId,
                        parent_span_id=span.parentSpanId or None,
                        kind=_KINDS.get(span.kind, "other"),
                        service=service,
                        peer=_text(span.attributes, "server.address") or _text(span.attributes, "net.peer.name"),
                        start=_EPOCH + timedelta(microseconds=span.startTimeUnixNano // 1000),
                    )
                )
    return spans


def _text(attributes: list[_Attribute], key: str) -> str | None:
    """The attribute's non-empty string value, if it has one."""
    return next((a.value.stringValue or None for a in attributes if a.key == key), None)
