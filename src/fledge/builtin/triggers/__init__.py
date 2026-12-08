"""Built-in triggers."""

from fledge.builtin.triggers.github import GitHubIssues, GitHubPullRequests
from fledge.builtin.triggers.linear import LinearIssues

__all__ = ["GitHubIssues", "GitHubPullRequests", "LinearIssues"]
