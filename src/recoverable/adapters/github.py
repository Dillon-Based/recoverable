"""Post the Resilience Check comment to a pull request, read its labels, runs and merge through the GitHub REST API (stdlib HTTP only)."""

import datetime
import json
import re
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass
from http.client import HTTPException
from typing import Any
from urllib.error import URLError
from urllib.parse import quote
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


def _pages(urlopen: Callable[..., Any], url: str, token: str, root: str) -> Iterator[tuple[str, Any]]:
    """Each page's URL and decoded body, following `rel="next"` links that stay inside the API root."""
    while url:
        page, link = _call(urlopen, "GET", url, token)
        yield url, page
        match = _NEXT.search(link)
        url = match[1] if match else ""
        if url and not url.startswith(root + "/"):
            raise GithubError(f"GET {url}: next page is outside {root}")


@dataclass(frozen=True)
class PullRequest:
    number: int
    head_ref: str


def _pulls_of(repo: str, sha: str, token: str, api_url: str, urlopen: Callable[..., Any]) -> list[dict[str, Any]]:
    root = api_url.rstrip("/")
    found: list[dict[str, Any]] = []
    for url, page in _pages(urlopen, f"{root}/repos/{repo}/commits/{sha}/pulls?per_page=100", token, root):
        if not isinstance(page, list) or not all(isinstance(item, dict) for item in page):
            raise GithubError(f"GET {url}: expected a list of pull requests")
        found += page
    return found


def pull_request_numbers(
    repo: str,
    sha: str,
    token: str,
    api_url: str = "https://api.github.com",
    urlopen: Callable[..., Any] = _urlopen,
) -> tuple[int, ...]:
    """The number of every pull request the commit is associated with, over every page."""
    numbers = []
    for item in _pulls_of(repo, sha, token, api_url, urlopen):
        if not isinstance(item.get("number"), int):
            raise GithubError(f"GET {repo} commit {sha} pulls: a pull request without a number")
        numbers.append(item["number"])
    return tuple(numbers)


def pull_request_commits(
    repo: str,
    number: int,
    token: str,
    api_url: str = "https://api.github.com",
    urlopen: Callable[..., Any] = _urlopen,
) -> frozenset[str]:
    """The SHA of every commit of the pull request, over every page (the API lists at most 250)."""
    root = api_url.rstrip("/")
    shas: set[str] = set()
    for url, page in _pages(urlopen, f"{root}/repos/{repo}/pulls/{number}/commits?per_page=100", token, root):
        if not isinstance(page, list):
            raise GithubError(f"GET {url}: expected a list of commits")
        for item in page:
            sha = item.get("sha") if isinstance(item, dict) else None
            if not isinstance(sha, str):
                raise GithubError(f"GET {url}: a commit without a SHA")
            shas.add(sha)
    return frozenset(shas)


def merged_pull_request(
    repo: str,
    sha: str,
    token: str,
    api_url: str = "https://api.github.com",
    urlopen: Callable[..., Any] = _urlopen,
) -> PullRequest | None:
    """The merged pull request whose `merge_commit_sha` is `sha`, or None when the commit is not a pull request merge."""
    for item in _pulls_of(repo, sha, token, api_url, urlopen):
        if item.get("merge_commit_sha") != sha or not item.get("merged_at"):
            continue
        head = item.get("head")
        ref = head.get("ref") if isinstance(head, dict) else None
        if not isinstance(item.get("number"), int) or not isinstance(ref, str):
            raise GithubError(f"GET {repo} commit {sha} pulls: a pull request without a number or head branch")
        return PullRequest(item["number"], ref)
    return None


def first_parent(
    repo: str,
    sha: str,
    token: str,
    api_url: str = "https://api.github.com",
    urlopen: Callable[..., Any] = _urlopen,
) -> str:
    """The commit's first parent; GithubError when it has none."""
    url = f"{api_url.rstrip('/')}/repos/{repo}/commits/{sha}"
    body, _ = _call(urlopen, "GET", url, token)
    parents = body.get("parents") if isinstance(body, dict) else None
    first = parents[0].get("sha") if isinstance(parents, list) and parents and isinstance(parents[0], dict) else None
    if not isinstance(first, str):
        raise GithubError(f"GET {url}: the commit has no parent")
    return first


def list_completed_runs(
    repo: str,
    workflow: str,
    day: datetime.date | None,
    token: str,
    api_url: str = "https://api.github.com",
    urlopen: Callable[..., Any] = _urlopen,
    *,
    branch: str | None = None,
    head_shas: Collection[str] | None = None,
) -> tuple[WorkflowRun, ...]:
    """Every completed run of the workflow, over every page, created on the UTC `day` when given.

    `branch` limits the runs to that head branch and `head_shas` to those of one of these head commits.
    """
    root = api_url.rstrip("/")
    query = "status=completed"
    if day is not None:
        query += f"&created={day.isoformat()}"
    if branch is not None:
        query += f"&branch={quote(branch, safe='')}"
    runs: list[WorkflowRun] = []
    for url, page in _pages(
        urlopen, f"{root}/repos/{repo}/actions/workflows/{workflow}/runs?{query}&per_page=100", token, root
    ):
        items = page.get("workflow_runs") if isinstance(page, dict) else None
        if not isinstance(items, list):
            raise GithubError(f"GET {url}: expected a list of workflow runs")
        for item in items:
            try:
                if head_shas is not None and item.get("head_sha") not in head_shas:
                    continue
                runs.append(WorkflowRun.model_validate({k: item.get(k) for k in WorkflowRun.model_fields}))
            except (ValidationError, AttributeError) as exc:
                raise GithubError(f"GET {url}: unreadable workflow run: {exc}") from None
    return tuple(runs)
