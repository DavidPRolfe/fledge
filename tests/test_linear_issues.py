import json
from collections.abc import Callable
from datetime import UTC, datetime

import httpx
import pytest

from fledge.builtin.triggers import LinearIssues
from fledge.builtin.triggers.linear import LinearIssuesTrigger, MissingApiKeyError
from fledge.core import WorkItem
from fledge.triggers import Comment, Trigger, TriggerCheckError

Handler = Callable[[httpx.Request], httpx.Response]


@pytest.fixture(autouse=True)
def linear_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LINEAR_API_KEY", "test-key")


def make_trigger(handler: Handler) -> LinearIssuesTrigger:
    return LinearIssuesTrigger(
        team="ENG",
        label="fledge",
        repo="acme/widgets",
        transport=httpx.MockTransport(handler),
    )


def variables(request: httpx.Request) -> dict[str, object]:
    body = json.loads(request.content)
    assert isinstance(body, dict)
    found = body["variables"]
    assert isinstance(found, dict)
    return found


def page(nodes: list[dict[str, object]], end_cursor: str | None = None) -> object:
    return {
        "pageInfo": {"hasNextPage": end_cursor is not None, "endCursor": end_cursor},
        "nodes": nodes,
    }


def issue(number: int, description: str | None = "text") -> dict[str, object]:
    return {
        "id": f"uuid-{number}",
        "identifier": f"ENG-{number}",
        "title": f"Issue {number}",
        "description": description,
        "url": f"https://linear.app/acme/issue/ENG-{number}",
    }


def test_spec_starts_a_trigger() -> None:
    trigger = LinearIssues(team="ENG", label="fledge", repo="acme/widgets").start()
    assert isinstance(trigger, Trigger)


@pytest.mark.parametrize(
    ("team", "label", "repo"),
    [("", "fledge", "acme/widgets"), ("ENG", "", "acme/widgets"), ("ENG", "x", "acme")],
)
def test_spec_rejects_bad_arguments(team: str, label: str, repo: str) -> None:
    with pytest.raises(ValueError, match="must be"):
        LinearIssues(team=team, label=label, repo=repo)


def test_missing_api_key_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LINEAR_API_KEY")
    with pytest.raises(MissingApiKeyError):
        LinearIssuesTrigger(team="ENG", label="fledge", repo="acme/widgets")


def test_poll_asks_for_the_team_and_label_and_follows_pages() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if variables(request)["after"] == "cursor-1":
            issues = page([issue(2, description=None)])
        else:
            issues = page([issue(1)], end_cursor="cursor-1")
        return httpx.Response(200, json={"data": {"issues": issues}})

    items = make_trigger(handler).poll()

    assert items == [
        WorkItem(
            external_id="uuid-1",
            title="Issue 1",
            body="text",
            url="https://linear.app/acme/issue/ENG-1",
            repo_url="https://github.com/acme/widgets.git",
            ref="ENG-1",
        ),
        WorkItem(
            external_id="uuid-2",
            title="Issue 2",
            body="",
            url="https://linear.app/acme/issue/ENG-2",
            repo_url="https://github.com/acme/widgets.git",
            ref="ENG-2",
        ),
    ]
    first = requests[0]
    assert str(first.url) == "https://api.linear.app/graphql"
    assert first.headers["Authorization"] == "test-key"
    assert variables(first) == {"team": "ENG", "label": "fledge", "after": None}


def test_poll_guidance_asks_since_and_skips_comments_without_a_user() -> None:
    since = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        comments = page(
            [
                {"id": "c1", "body": "do this", "user": {"name": "Alice"}},
                {"id": "c2", "body": "synced", "user": None},
            ]
        )
        return httpx.Response(200, json={"data": {"issue": {"comments": comments}}})

    comments = make_trigger(handler).poll_guidance("uuid-5", since)

    assert comments == [Comment(external_id="c1", author="Alice", body="do this")]
    assert variables(seen[0]) == {
        "id": "uuid-5",
        "since": "2026-01-01T12:00:00+00:00",
        "after": None,
    }


def test_http_error_propagates() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502)

    with pytest.raises(httpx.HTTPStatusError):
        make_trigger(handler).poll()


def test_rejected_query_reports_linears_reason() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"errors": [{"message": "bad filter"}]})

    with pytest.raises(RuntimeError, match="bad filter"):
        make_trigger(handler).poll()


def teams(nodes: list[dict[str, object]]) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        assert variables(request) == {"team": "ENG"}
        return httpx.Response(200, json={"data": {"teams": {"nodes": nodes}}})

    return handler


def test_check_passes_when_the_key_can_see_the_team() -> None:
    make_trigger(teams([{"id": "team-1"}])).check()


@pytest.mark.parametrize(
    ("handler", "message"),
    [
        (lambda request: httpx.Response(401), "rejected LINEAR_API_KEY"),
        (teams([]), "cannot see a Linear team with key 'ENG'"),
    ],
)
def test_check_names_what_is_wrong(handler: Handler, message: str) -> None:
    with pytest.raises(TriggerCheckError, match=message):
        make_trigger(handler).check()
