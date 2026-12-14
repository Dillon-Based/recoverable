"""`adapters.otel_s3`: OTLP JSON from a directory or a bucket. No test reaches AWS."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError, NoCredentialsError

from recoverable.adapters.otel_s3 import TraceSourceError, read_traces
from tests.support import otlp


def _write(path: Path, document: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")


@pytest.mark.p1
def test_json_files_are_read_recursively_and_other_files_are_not(tmp_path: Path, as_of: datetime) -> None:
    _write(tmp_path / "b.json", otlp.export("api", otlp.span(as_of, server__address="new", net__peer__name="old")))
    _write(tmp_path / "year=2026/month=12/a.json", otlp.export(None, otlp.span(as_of, kind=1, net__peer__name="db")))
    (tmp_path / "notes.txt").write_text("not a trace", encoding="utf-8")

    spans = read_traces(str(tmp_path), as_of)

    assert [(s.service, s.kind, s.peer, s.parent_span_id, s.start) for s in spans] == [
        ("api", "client", "new", None, as_of),
        ("unknown_service", "other", "db", None, as_of),
    ]


@pytest.mark.p1
@pytest.mark.parametrize(
    ("content", "problem"),
    [
        (b"{", "not JSON"),
        (b"\x1f\x8b", "not JSON"),
        (b"{}", "resourceSpans: Field required"),
        (b'{"resourceMetrics": []}', "not an OTLP JSON trace export"),
        (b'{"resourceSpans": [{"scopeSpans": [{"spans": [{"traceId": "t"}]}]}]}', "spanId"),
    ],
    ids=["bad-json", "gzip", "empty-object", "metrics", "span-without-id"],
)
def test_a_file_that_is_not_an_otlp_trace_export_is_refused(
    tmp_path: Path, as_of: datetime, content: bytes, problem: str
) -> None:
    (tmp_path / "bad.json").write_bytes(content)

    with pytest.raises(TraceSourceError, match=problem) as caught:
        read_traces(str(tmp_path), as_of)

    assert "bad.json" in str(caught.value)


@pytest.mark.p1
def test_a_source_that_is_not_a_directory_is_refused(tmp_path: Path, as_of: datetime) -> None:
    with pytest.raises(TraceSourceError, match="not a directory"):
        read_traces(str(tmp_path / "missing"), as_of)


class _Bucket:
    """The two S3 calls the adapter makes, over `{key: (modified, document)}`."""

    def __init__(self, objects: dict[str, tuple[datetime, object]], error: Exception | None = None) -> None:
        self.objects = objects
        self.error = error
        self.listed: list[tuple[str, str]] = []
        self.fetched: list[str] = []

    def get_paginator(self, operation: str) -> _Bucket:
        assert operation == "list_objects_v2"
        return self

    def paginate(self, *, Bucket: str, Prefix: str) -> list[dict[str, Any]]:
        if self.error:
            raise self.error
        self.listed.append((Bucket, Prefix))
        # One page per object, and the empty page S3 gives for no match.
        return [
            {"Contents": [{"Key": key, "LastModified": modified}]} for key, (modified, _) in self.objects.items()
        ] + [{}]

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        self.fetched.append(Key)
        return {"Body": BytesIO(json.dumps(self.objects[Key][1]).encode())}


@pytest.mark.p1
def test_only_objects_modified_since_the_window_start_are_fetched(as_of: datetime) -> None:
    export = otlp.export("api", otlp.span(as_of, server__address="db"))
    bucket = _Bucket(
        {
            "traces/old": (as_of - timedelta(seconds=1), export),
            "traces/folder/": (as_of, None),
            "traces/at-start": (as_of, export),
            "traces/later": (as_of + timedelta(minutes=1), export),
        }
    )

    spans = read_traces("s3://bucket/traces/", as_of + timedelta(microseconds=5), client=bucket)

    assert bucket.listed == [("bucket", "traces/")]
    assert bucket.fetched == ["traces/at-start", "traces/later"]
    assert len(spans) == 2


@pytest.mark.p1
@pytest.mark.parametrize(
    ("error", "problem"),
    [
        (ClientError({"Error": {"Code": "NoSuchBucket", "Message": "gone"}}, "ListObjectsV2"), "NoSuchBucket"),
        (NoCredentialsError(), "credentials"),
    ],
    ids=["client-error", "no-credentials"],
)
def test_a_bucket_error_is_a_trace_source_error(as_of: datetime, error: Exception, problem: str) -> None:
    with pytest.raises(TraceSourceError, match=problem):
        read_traces("s3://bucket", as_of, client=_Bucket({}, error))


@pytest.mark.p1
def test_a_bad_object_is_named_and_a_url_needs_a_bucket(as_of: datetime) -> None:
    with pytest.raises(TraceSourceError, match="s3://bucket/x/metrics: not an OTLP"):
        read_traces("s3://bucket", as_of, client=_Bucket({"x/metrics": (as_of, {})}))
    with pytest.raises(TraceSourceError, match="no bucket"):
        read_traces("s3://", as_of, client=_Bucket({}))
