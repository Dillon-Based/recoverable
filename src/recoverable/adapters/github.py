"""Post the Resilience Check comment to a pull request and read its labels through the GitHub REST API (stdlib HTTP only)."""

import datetime
import json
import re
from collections.abc import Callable
from http.client import HTTPException
from typing import Any
from urllib.error import URLError
from urllib.request import Request
from urllib.request import urlopen as _urlopen

from pydantic import ValidationError

from recoverable.core.check import MARKER
from recoverable.core.model.slo import WorkflowRun

_NEXT = re.compile(r'<([^>]+)>\s*;\s*rel="next"')
_TIMEOUT_S = 30


class GithubError(Exception):
    """The API refused, could not be reached or answered something unreadable."""


def _call(
    urlopen: Callable[..., Any], method: str, url: str, token: str, payload: dict | None = None
) -> tuple[Any, str]:
    """The decoded JSON body and the `Link` header of one request."""
    request = Request(  # noqa: S310 - the API root: GITHUB_API_URL or https://api.github.com
        url,
        data=None if payload is None else json.dumps(payload).encode("utf-8"),
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "recoverable",
            **({} if payload is None else {"Content-Type": "application/json"}),
        },
    )
    try:
        with urlopen(request, timeout=_TIMEOUT_S) as response:
            return json.loads(response.read().decode("utf-8")), response.headers.get("Link") or ""
    except URLError as exc:  # HTTPError is a URLError
        raise GithubError(f"{method} {url}: {getattr(exc, 'code', None) or exc.reason}") from None
    except (OSError, UnicodeError, ValueError, HTTPException) as exc:
        raise GithubError(f"{method} {url}: {exc}") from None


def _marked(urlopen: Callable[..., Any], url: str, token: str, root: str) -> dict | None:
    """The first comment whose body starts with the marker, over every page."""
    while url:
        page, link = _call(urlopen, "GET", url, token)
        if not isinstance(page, list):
            raise GithubError(f"GET {url}: expected a list of comments")
        for comment in page:
            if isinstance(comment, dict) and str(comment.get("body") or "").startswith(MARKER):
                return comment
        match = _NEXT.search(link)
        url = match[1] if match else ""
        if url and not url.startswith(root + "/"):
            raise GithubError(f"GET {url}: next page is outside {root}")
    return None


def upsert_comment(
    repo: str,
    number: int,
    body: str,
    token: str,
    api_url: str = "https://api.github.com",
    urlopen: Callable[..., Any] = _urlopen,
) -> None:
    """Update the pull request's comment that starts with the marker, or create it; one comment only."""
    root = api_url.rstrip("/")
    issue = f"{root}/repos/{repo}/issues"
    found = _marked(urlopen, f"{issue}/{number}/comments?per_page=100", token, root)
    if found is None:
        _call(urlopen, "POST", f"{issue}/{number}/comments", token, {"body": body})
    else:
        _call(urlopen, "PATCH", f"{issue}/comments/{found['id']}", token, {"body": body})


def list_labels(
    repo: str,
    number: int,
    token: str,
    api_url: str = "https://api.github.com",
    urlopen: Callable[..., Any] = _urlopen,
) -> tuple[str, ...]:
    """The name of every label on the pull request, over every page, as the API gives them."""
    root = api_url.rstrip("/")
    url = f"{root}/repos/{repo}/issues/{number}/labels?per_page=100"
    names: list[str] = []
    while url:
        page, link = _call(urlopen, "GET", url, token)
        if not isinstance(page, list):
            raise GithubError(f"GET {url}: expected a list of labels")
        for label in page:
            name = label.get("name") if isinstance(label, dict) else None
            if not isinstance(name, str):
                raise GithubError(f"GET {url}: a label without a name")
            names.append(name)
        match = _NEXT.search(link)
        url = match[1] if match else ""
        if url and not url.startswith(root + "/"):
            raise GithubError(f"GET {url}: next page is outside {root}")
    return tuple(names)


def list_completed_runs(
    repo: str,
    workflow: str,
    day: datetime.date,
    token: str,
    api_url: str = "https://api.github.com",
    urlopen: Callable[..., Any] = _urlopen,
) -> tuple[WorkflowRun, ...]:
    """Every completed run of the workflow created on the UTC day, over every page."""
    root = api_url.rstrip("/")
    url = (
        f"{root}/repos/{repo}/actions/workflows/{workflow}/runs?status=completed&created={day.isoformat()}&per_page=100"
    )
    runs: list[WorkflowRun] = []
    while url:
        page, link = _call(urlopen, "GET", url, token)
        items = page.get("workflow_runs") if isinstance(page, dict) else None
        if not isinstance(items, list):
            raise GithubError(f"GET {url}: expected a list of workflow runs")
        for item in items:
            try:
                runs.append(WorkflowRun.model_validate({k: item.get(k) for k in WorkflowRun.model_fields}))
            except (ValidationError, AttributeError) as exc:
                raise GithubError(f"GET {url}: unreadable workflow run: {exc}") from None
        match = _NEXT.search(link)
        url = match[1] if match else ""
        if url and not url.startswith(root + "/"):
            raise GithubError(f"GET {url}: next page is outside {root}")
    return tuple(runs)
