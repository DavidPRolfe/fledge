"""GitHub pull requests, and the API client the GitHub trigger shares."""

from fledge.builtin.github.pulls import (
    PullRequest,
    checks_green,
    mark_ready,
    merged,
    open_pull_request,
    push,
)

__all__ = [
    "PullRequest",
    "checks_green",
    "mark_ready",
    "merged",
    "open_pull_request",
    "push",
]
