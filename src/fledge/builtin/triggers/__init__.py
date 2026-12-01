"""Built-in triggers."""

from fledge.builtin.triggers.github import GitHubIssues, GitHubPullRequests

__all__ = ["GitHubIssues", "GitHubPullRequests"]
