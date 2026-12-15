"""`adapters.github`: one comment, created once and updated after, and the pull request's labels, from recorded exchanges."""

from __future__ import annotations

from typing import ClassVar

import pytest

from recoverable.adapters.github import GithubError, list_labels, upsert_comment
from recoverable.core.check import MARKER
from tests.support.github_replay import COMMENTS, LABELS, Replay

pytestmark = pytest.mark.p1

API = "https://api.test"
LIST = f"{COMMENTS}?per_page=100"
PAGE_TWO = f"{COMMENTS}?per_page=100&page=2"
BODY = f"{MARKER}\n\nthe comment\n"


def _post(replay: Replay, **kwargs) -> None:
    upsert_comment("octo/demo", 7, BODY, "tok", API, urlopen=replay.urlopen, **kwargs)


@pytest.mark.covers("6.3:AC-1")
def test_first_run_posts_the_body_once():
    replay = Replay(API, {("GET", LIST): ["list-empty"], ("POST", COMMENTS): ["create"]})

    _post(replay)

    assert [(m, t) for m, t, _ in replay.requests] == [("GET", LIST), ("POST", COMMENTS)]
    assert replay.requests[-1][2] == {"body": BODY}
    assert set(replay.tokens) == {"Bearer tok"}


@pytest.mark.covers("6.3:AC-1")
def test_rerun_patches_the_comment_found_on_a_later_page_and_posts_nothing():
    replay = Replay(
        API,
        {
            ("GET", LIST): ["list-page-one"],
            ("GET", PAGE_TWO): ["list-page-two"],
            ("PATCH", "/repos/octo/demo/issues/comments/4242"): ["update"],
        },
    )

    _post(replay)

    assert [m for m, _, _ in replay.requests] == ["GET", "GET", "PATCH"]
    assert replay.requests[-1][2] == {"body": BODY}


def test_marker_inside_another_comment_is_not_matched():
    replay = Replay(
        API, {("GET", LIST): ["list-page-one"], ("GET", PAGE_TWO): ["list-empty"], ("POST", COMMENTS): ["create"]}
    )

    _post(replay)

    assert [m for m, _, _ in replay.requests] == ["GET", "GET", "POST"]


@pytest.mark.parametrize("answer", ["forbidden", None])
@pytest.mark.covers("6.3:AC-3")
def test_failed_api_call_raises_github_error(answer):
    routes = {("GET", LIST): [answer]} if answer else {}

    with pytest.raises(GithubError, match="GET"):
        _post(Replay(API, routes))


def test_unreachable_api_raises_github_error():
    def refuse(request, timeout=None):
        raise ConnectionRefusedError("no route")

    with pytest.raises(GithubError, match="no route"):
        upsert_comment("octo/demo", 7, BODY, "tok", API, urlopen=refuse)


@pytest.mark.parametrize("payload", [b"<html>captive portal</html>", b"{}"], ids=["not JSON", "not a list"])
def test_unreadable_comment_list_raises_github_error(payload):
    class Response:
        headers: ClassVar[dict[str, str]] = {}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return payload

    with pytest.raises(GithubError):
        upsert_comment("octo/demo", 7, BODY, "tok", API, urlopen=lambda request, timeout=None: Response())


def test_next_page_outside_the_api_root_is_refused():
    replay = Replay("https://evil.test", {("GET", LIST): ["list-page-one"]})

    def urlopen(request, timeout=None):
        request.full_url = request.full_url.replace(API, "https://evil.test")
        return replay.urlopen(request, timeout)

    with pytest.raises(GithubError, match="outside"):
        upsert_comment("octo/demo", 7, BODY, "tok", API, urlopen=urlopen)


# The pull request's labels (story 14.6).

LABELS_LIST = f"{LABELS}?per_page=100"


def _labels(replay: Replay) -> tuple[str, ...]:
    return list_labels("octo/demo", 7, "tok", API, urlopen=replay.urlopen)


@pytest.mark.covers("14.6:verify")
def test_labels_are_read_over_every_page_with_the_token():
    replay = Replay(
        API, {("GET", LABELS_LIST): ["labels-page-one"], ("GET", f"{LABELS_LIST}&page=2"): ["labels-page-two"]}
    )

    assert _labels(replay) == ("rollback-tested", "bug", "deploy-window", "canary")
    assert [(m, t) for m, t, _ in replay.requests] == [("GET", LABELS_LIST), ("GET", f"{LABELS_LIST}&page=2")]
    assert set(replay.tokens) == {"Bearer tok"}


@pytest.mark.covers("14.6:verify")
def test_no_labels_is_empty():
    assert _labels(Replay(API, {("GET", LABELS_LIST): ["list-empty"]})) == ()


@pytest.mark.covers("14.6:verify")
@pytest.mark.parametrize("answer", ["forbidden", None])
def test_a_failed_labels_call_raises_github_error(answer):
    routes = {("GET", LABELS_LIST): [answer]} if answer else {}

    with pytest.raises(GithubError, match="GET"):
        _labels(Replay(API, routes))


@pytest.mark.covers("14.6:verify")
@pytest.mark.parametrize(
    "payload",
    [b"<html>captive portal</html>", b"{}", b'[{"id": 1}]', b'[{"name": 7}]', b'["canary"]'],
    ids=["not JSON", "not a list", "no name", "name not a string", "not an object"],
)
def test_an_unreadable_labels_page_raises_github_error(payload):
    class Response:
        headers: ClassVar[dict[str, str]] = {}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return payload

    with pytest.raises(GithubError):
        list_labels("octo/demo", 7, "tok", API, urlopen=lambda request, timeout=None: Response())


@pytest.mark.covers("14.6:verify")
def test_a_labels_page_outside_the_api_root_is_refused():
    replay = Replay("https://evil.test", {("GET", LABELS_LIST): ["labels-page-one"]})

    def urlopen(request, timeout=None):
        request.full_url = request.full_url.replace(API, "https://evil.test")
        return replay.urlopen(request, timeout)

    with pytest.raises(GithubError, match="outside"):
        list_labels("octo/demo", 7, "tok", API, urlopen=urlopen)
