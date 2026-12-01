import json
from collections.abc import Callable
from datetime import UTC, datetime

import httpx
import pytest

from fledge.builtin.triggers import GitHubPullRequests
from fledge.builtin.triggers.github import GitHubPullRequestsTrigger
from fledge.core import WorkItem
from fledge.triggers import Comment, Source, Trigger, TriggerCheckError

Handler = Callable[[httpx.Request], httpx.Response]
SHA = "a" * 40


@pytest.fixture(autouse=True)
def github_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")


def make_trigger(handler: Handler) -> GitHubPullRequestsTrigger:
    return GitHubPullRequestsTrigger(
        repo="acme/widgets", transport=httpx.MockTransport(handler)
    )


def pull(
    number: int, checks: str | None = "SUCCESS", *, draft: bool = False
) -> dict[str, object]:
    rollup = None if checks is None else {"state": checks}
    return {
        "number": number,
        "title": f"Pull {number}",
        "body": "text",
        "url": f"https://github.com/acme/widgets/pull/{number}",
        "isDraft": draft,
        "commits": {"nodes": [{"commit": {"oid": SHA, "statusCheckRollup": rollup}}]},
    }


def page(pulls: list[dict[str, object]], cursor: str | None = None) -> httpx.Response:
    page_info = {"hasNextPage": cursor is not None, "endCursor": cursor}
    connection = {"pageInfo": page_info, "nodes": pulls}
    return httpx.Response(
        200, json={"data": {"repository": {"pullRequests": connection}}}
    )


def work_item(number: int) -> WorkItem:
    return WorkItem(
        external_id=f"{number}@{SHA}",
        title=f"Pull {number}",
        body="text",
        url=f"https://github.com/acme/widgets/pull/{number}",
        repo_url="https://github.com/acme/widgets.git",
        ref=f"acme/widgets#{number}",
    )


def test_spec_starts_a_trigger_for_pull_requests() -> None:
    spec = GitHubPullRequests(repo="acme/widgets")

    assert isinstance(spec.start(), Trigger)
    assert spec.source == Source("github.pull_request", "GitHub pull request")


def test_spec_refuses_a_malformed_repo() -> None:
    with pytest.raises(ValueError, match="owner/name"):
        GitHubPullRequests(repo="widgets")


def test_poll_returns_ready_pull_requests_with_passing_checks_from_every_page() -> None:
    variables: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/graphql"
        assert request.headers["Authorization"] == "Bearer test-token"
        sent = json.loads(request.content)["variables"]
        variables.append(sent)
        if sent["after"] == "cursor-1":
            return page([pull(5), pull(6, None)])
        return page(
            [pull(1), pull(2, draft=True), pull(3, "PENDING"), pull(4, "FAILURE")],
            cursor="cursor-1",
        )

    items = make_trigger(handler).poll()

    assert items == [work_item(1), work_item(5)]
    assert variables == [
        {"owner": "acme", "name": "widgets", "after": None},
        {"owner": "acme", "name": "widgets", "after": "cursor-1"},
    ]


def test_poll_raises_what_graphql_reports() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"errors": [{"message": "no such repo"}]})

    with pytest.raises(RuntimeError, match="no such repo"):
        make_trigger(handler).poll()


def test_poll_guidance_reads_the_pull_request_conversation() -> None:
    since = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        comment = {
            "id": 2,
            "body": "looks risky",
            "user": {"login": "alice", "type": "User"},
            "created_at": "2026-01-01T13:00:00Z",
        }
        return httpx.Response(200, json=[comment])

    comments = make_trigger(handler).poll_guidance(f"5@{SHA}", since)

    assert comments == [Comment(external_id="2", author="alice", body="looks risky")]
    assert seen[0].url.path == "/repos/acme/widgets/issues/5/comments"


def access(pulls: int = 200, push: int = 200) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        match (request.url.host, request.url.path):
            case ("api.github.com", "/repos/acme/widgets"):
                return httpx.Response(200, json={})
            case ("api.github.com", "/repos/acme/widgets/pulls"):
                return httpx.Response(pulls, json=[])
            case ("github.com", "/acme/widgets.git/info/refs"):
                return httpx.Response(push)
        raise AssertionError(f"unexpected request {request.url}")

    return handler


def test_check_passes_when_the_token_can_read_and_push() -> None:
    make_trigger(access()).check()


@pytest.mark.parametrize(
    ("handler", "message"),
    [
        (access(pulls=403), "cannot read the pull requests of acme/widgets"),
        (access(push=403), "cannot push to acme/widgets"),
    ],
)
def test_check_names_the_missing_access(handler: Handler, message: str) -> None:
    with pytest.raises(TriggerCheckError, match=message):
        make_trigger(handler).check()
