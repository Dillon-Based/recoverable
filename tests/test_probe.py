from urllib.error import HTTPError, URLError
from unittest.mock import patch

import pytest

from recoverable.adapters.probes.http import NoRedirect, probe_once, run_probe


def test_probe_success_and_http_failure():
    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
    with patch("recoverable.adapters.probes.http.build_opener") as opener:
        opener.return_value.open.return_value = Response()
        assert probe_once("http://example.invalid") == (True, "HTTP 200")
        assert isinstance(opener.call_args.args[0], NoRedirect)
        opener.return_value.open.side_effect = URLError("offline")
        assert probe_once("http://example.invalid")[0] is False
        opener.return_value.open.side_effect = HTTPError("http://example.invalid", 302, "Found", {}, None)
        assert probe_once("http://example.invalid")[0] is False
    assert NoRedirect().redirect_request(None, None, 302, "Found", {}, "http://other.invalid") is None


def test_probe_reports_failures_and_continues_on_one_second_schedule():
    now = [0.0]
    lines = []
    results = iter([(True, "HTTP 200"), (False, "timeout"), (True, "HTTP 200")])
    starts = []
    def probe(target):
        starts.append(now[0])
        return next(results)
    def sleep(seconds):
        now[0] += seconds
        if now[0] == 3:
            raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        run_probe("http://example.invalid", probe=probe, report=lines.append,
                  clock=lambda: now[0], sleep=sleep)
    assert starts == [0, 1, 2]
    assert [line.split()[0] for line in lines] == ["SUCCESS", "FAILURE", "SUCCESS"]
