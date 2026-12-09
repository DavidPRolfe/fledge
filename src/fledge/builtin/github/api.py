"""What the GitHub trigger and the pull request calls share to reach the API."""

import os
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from pydantic import BaseModel

from fledge.git import GITHUB_TOKEN_ENV
from fledge.triggers import TriggerCheckError

API_URL = "https://api.github.com"
GIT_URL = "https://github.com"


class MissingTokenError(RuntimeError):
    pass


class RateLimitError(RuntimeError):
    pass


class RepositoryMovedError(TriggerCheckError):
    def __init__(self, repo: str) -> None:
        super().__init__(
            f"GitHub repository {repo} has moved (HTTP 301), probably renamed or "
            "transferred. Update the repo= in the workflow."
        )


class User(BaseModel):
    login: str
    type: str


class IssueComment(BaseModel):
    """A comment on an issue or in a pull request's conversation."""

    id: int
    body: str
    user: User
    created_at: datetime


_REPO = re.compile(r"[\w.-]+/[\w.-]+")


def check_repo(repo: str) -> None:
    if not _REPO.fullmatch(repo):
        raise ValueError(f"repo must be 'owner/name', got {repo!r}")


def token() -> str:
    value = os.environ.get(GITHUB_TOKEN_ENV)
    if not value:
        raise MissingTokenError(f"{GITHUB_TOKEN_ENV} is not set")
    return value


def headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


@dataclass(frozen=True)
class _Cached:
    etag: str
    headers: httpx.Headers
    raw: bytes


# Enough for every GET that many concurrent runs repeat on each poll.
_CACHE_SIZE = 4096
_cache: OrderedDict[str, _Cached] = OrderedDict()
# Waits are polled from worker threads.
_cache_lock = threading.Lock()


class _CachingTransport(httpx.BaseTransport):
    """Revalidates repeated GETs with their ETag.

    Every run's poll fetches the same pull request, reviews, comments and
    checks again and again. GitHub answers an unchanged one with 304 Not
    Modified, which does not count against the token's hourly rate limit.
    """

    def __init__(self, inner: httpx.BaseTransport) -> None:
        self._inner = inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.method != "GET":
            return self._inner.handle_request(request)
        key = f"{request.headers.get('Accept')} {request.url}"
        with _cache_lock:
            cached = _cache.get(key)
            if cached is not None:
                _cache.move_to_end(key)
        if cached is not None:
            request.headers["If-None-Match"] = cached.etag
        response = self._inner.handle_request(request)
        if response.status_code == httpx.codes.NOT_MODIFIED and cached is not None:
            response.close()
            return httpx.Response(
                httpx.codes.OK,
                headers=cached.headers,
                stream=httpx.ByteStream(cached.raw),
                request=request,
            )
        etag = response.headers.get("ETag")
        if response.status_code != httpx.codes.OK or etag is None:
            return response
        # Raw, not decoded: the stored headers still name the content encoding.
        stream = response.stream
        if not isinstance(stream, httpx.SyncByteStream):
            raise TypeError(f"a sync transport returned {type(stream).__name__}")
        raw = b"".join(stream)
        response.close()
        with _cache_lock:
            _cache[key] = _Cached(etag, response.headers, raw)
            _cache.move_to_end(key)
            while len(_cache) > _CACHE_SIZE:
                _cache.popitem(last=False)
        return httpx.Response(
            response.status_code,
            headers=response.headers,
            stream=httpx.ByteStream(raw),
            request=request,
            extensions=response.extensions,
        )

    def close(self) -> None:
        self._inner.close()


def _raise_if_rate_limited(response: httpx.Response) -> None:
    """Fail loudly, so running out of API budget is not mistaken for no access."""
    if response.status_code not in {
        httpx.codes.FORBIDDEN,
        httpx.codes.TOO_MANY_REQUESTS,
    }:
        return
    if response.headers.get("x-ratelimit-remaining") == "0":
        reset = datetime.fromtimestamp(int(response.headers["x-ratelimit-reset"]), UTC)
        raise RateLimitError(
            f"GitHub API rate limit used up: {response.headers['x-ratelimit-used']} "
            f"of {response.headers['x-ratelimit-limit']} requests this hour. "
            f"It resets at {reset:%H:%M} UTC"
        )
    if "retry-after" in response.headers:
        raise RateLimitError(
            "GitHub secondary rate limit hit; retry after "
            f"{response.headers['retry-after']} seconds"
        )


_REPO_PATH = re.compile(r"/repos/([\w.-]+/[\w.-]+)")


def _raise_if_moved(response: httpx.Response) -> None:
    # Redirects are not followed, so every call about a renamed repository
    # would otherwise end in an opaque HTTPStatusError.
    if response.status_code == httpx.codes.MOVED_PERMANENTLY:
        match = _REPO_PATH.match(response.request.url.path)
        if match:
            raise RepositoryMovedError(match.group(1))


def client(token: str, transport: httpx.BaseTransport | None = None) -> httpx.Client:
    """`transport` exists so tests can replace the network."""
    return httpx.Client(
        base_url=API_URL,
        headers=headers(token),
        transport=_CachingTransport(transport or httpx.HTTPTransport()),
        event_hooks={"response": [_raise_if_moved, _raise_if_rate_limited]},
    )


def get_pages(client: httpx.Client, path: str, params: dict[str, str]) -> list[bytes]:
    """The body of every page of a paginated listing."""
    pages: list[bytes] = []
    response = client.get(path, params={**params, "per_page": "100"})
    while True:
        response.raise_for_status()
        pages.append(response.content)
        next_url = response.links.get("next", {}).get("url")
        if next_url is None:
            return pages
        response = client.get(next_url)
