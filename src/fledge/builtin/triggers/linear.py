"""A trigger for labelled Linear issues, worked on in one GitHub repository."""

import os
from dataclasses import dataclass
from datetime import datetime

import httpx
from pydantic import BaseModel, Field

from fledge.builtin.github import api as github
from fledge.core import WorkItem
from fledge.triggers import Comment, Source, TriggerCheckError

API_URL = "https://api.linear.app/graphql"
LINEAR_API_KEY_ENV = "LINEAR_API_KEY"

_SOURCE = Source(kind="linear.issue", label="Linear issue")

_TEAM = """
query($team: String!) {
  teams(filter: {key: {eq: $team}}) { nodes { id } }
}
"""

_ISSUES = """
query($team: String!, $label: String!, $after: String) {
  issues(
    filter: {
      team: {key: {eq: $team}}
      labels: {name: {eq: $label}}
      state: {type: {nin: ["completed", "canceled"]}}
    }
    first: 100
    after: $after
  ) {
    pageInfo { hasNextPage endCursor }
    nodes { id identifier title description url }
  }
}
"""

_COMMENTS = """
query($id: String!, $since: DateTimeOrDuration!, $after: String) {
  issue(id: $id) {
    comments(filter: {createdAt: {gt: $since}}, first: 100, after: $after) {
      pageInfo { hasNextPage endCursor }
      nodes { id body user { name } }
    }
  }
}
"""


class MissingApiKeyError(RuntimeError):
    pass


class _GraphQLError(BaseModel):
    message: str


class _Answer[DataT: BaseModel](BaseModel):
    data: DataT | None = None
    errors: list[_GraphQLError] = Field(default_factory=list)


class _PageInfo(BaseModel):
    has_next_page: bool = Field(alias="hasNextPage")
    end_cursor: str | None = Field(alias="endCursor")


class _Team(BaseModel):
    id: str


class _Teams(BaseModel):
    nodes: list[_Team]


class _TeamData(BaseModel):
    teams: _Teams


class _Issue(BaseModel):
    id: str
    identifier: str
    title: str
    description: str | None
    url: str


class _Issues(BaseModel):
    page_info: _PageInfo = Field(alias="pageInfo")
    nodes: list[_Issue]


class _IssuesData(BaseModel):
    issues: _Issues


class _User(BaseModel):
    name: str


class _Comment(BaseModel):
    id: str
    body: str
    user: _User | None
    """Null for comments posted by integrations and agents."""


class _Comments(BaseModel):
    page_info: _PageInfo = Field(alias="pageInfo")
    nodes: list[_Comment]


class _IssueComments(BaseModel):
    comments: _Comments


class _CommentsData(BaseModel):
    issue: _IssueComments


def _data[DataT: BaseModel](
    response: httpx.Response, answer: type[_Answer[DataT]]
) -> DataT:
    # Linear reports a rejected query as HTTP 400 with the reason in the body.
    if response.status_code != httpx.codes.BAD_REQUEST:
        response.raise_for_status()
    parsed = answer.model_validate_json(response.content)
    if parsed.errors or parsed.data is None:
        raise RuntimeError(
            "Linear rejected a query: "
            + "; ".join(error.message for error in parsed.errors)
        )
    return parsed.data


class LinearIssuesTrigger:
    """Unfinished issues of the Linear team with key `team` carrying `label`.

    Runs work in the GitHub repository `repo` ("owner/name"). The API key is
    read from LINEAR_API_KEY when the trigger is constructed.

    `transport` exists so tests can replace the network; workflow code never
    passes it.
    """

    def __init__(
        self,
        team: str,
        label: str,
        repo: str,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        key = os.environ.get(LINEAR_API_KEY_ENV)
        if not key:
            raise MissingApiKeyError(f"{LINEAR_API_KEY_ENV} is not set")
        self._key = key
        self._team = team
        self._label = label
        self._repo = repo
        self._transport = transport

    def _client(self) -> httpx.Client:
        return httpx.Client(
            headers={"Authorization": self._key}, transport=self._transport
        )

    def check(self) -> None:
        """Check LINEAR_API_KEY is accepted and can see the team."""
        with self._client() as client:
            response = client.post(
                API_URL, json={"query": _TEAM, "variables": {"team": self._team}}
            )
        if response.status_code in (httpx.codes.UNAUTHORIZED, httpx.codes.FORBIDDEN):
            raise TriggerCheckError(
                f"Linear rejected {LINEAR_API_KEY_ENV} (HTTP {response.status_code})"
            )
        if not _data(response, _Answer[_TeamData]).teams.nodes:
            raise TriggerCheckError(
                f"{LINEAR_API_KEY_ENV} cannot see a Linear team with key {self._team!r}"
            )

    def poll(self) -> list[WorkItem]:
        items: list[WorkItem] = []
        after: str | None = None
        with self._client() as client:
            while True:
                response = client.post(
                    API_URL,
                    json={
                        "query": _ISSUES,
                        "variables": {
                            "team": self._team,
                            "label": self._label,
                            "after": after,
                        },
                    },
                )
                page = _data(response, _Answer[_IssuesData]).issues
                items += [
                    WorkItem(
                        external_id=issue.id,
                        title=issue.title,
                        body=issue.description or "",
                        url=issue.url,
                        repo_url=f"https://github.com/{self._repo}.git",
                        ref=issue.identifier,
                    )
                    for issue in page.nodes
                ]
                if not page.page_info.has_next_page:
                    return items
                after = page.page_info.end_cursor

    def poll_guidance(self, item_external_id: str, since: datetime) -> list[Comment]:
        if since.tzinfo is None:
            raise ValueError("since must be timezone-aware")
        comments: list[Comment] = []
        after: str | None = None
        with self._client() as client:
            while True:
                response = client.post(
                    API_URL,
                    json={
                        "query": _COMMENTS,
                        "variables": {
                            "id": item_external_id,
                            "since": since.isoformat(),
                            "after": after,
                        },
                    },
                )
                page = _data(response, _Answer[_CommentsData]).issue.comments
                comments += [
                    Comment(
                        external_id=comment.id,
                        author=comment.user.name,
                        body=comment.body,
                    )
                    for comment in page.nodes
                    if comment.user is not None
                ]
                if not page.page_info.has_next_page:
                    return comments
                after = page.page_info.end_cursor


@dataclass(frozen=True)
class LinearIssues:
    """Declares a LinearIssuesTrigger in workflow code; see TriggerSpec."""

    team: str
    label: str
    repo: str

    def __post_init__(self) -> None:
        github.check_repo(self.repo)
        if not self.team:
            raise ValueError("team must be non-empty")
        if not self.label:
            raise ValueError("label must be non-empty")

    @property
    def source(self) -> Source:
        return _SOURCE

    @property
    def description(self) -> str:
        return f"watching Linear team {self.team} for issues labelled {self.label}"

    def start(self) -> LinearIssuesTrigger:
        return LinearIssuesTrigger(self.team, self.label, self.repo)
