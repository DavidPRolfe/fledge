"""Fixes Linear bug tickets and merges each fix once a reviewer approves it.

One run follows each unfinished issue of the Linear team that carries the Bug
label. An agent reproduces the bug in a failing test, fixes it and opens a
pull request. It then answers failing checks, reviews and comments until a
reviewer approves the latest commit and its checks pass, and the workflow
merges the pull request.

`approved` is a custom wait. It gives the same feedback as the built-in
`merged`, and passes on an approval instead of waiting for someone to merge.

Add LINEAR_API_KEY to `.env` for the trigger.
"""

from datetime import UTC, datetime
from typing import Literal

import httpx
from pydantic import BaseModel, TypeAdapter

from fledge import Agent, Run, Verdict, WaitContext, until, wait, workflow
from fledge.builtin.github import (
    PullRequest,
    api,
    checks_green,
    mark_ready,
    merge,
    open_pull_request,
    push,
)
from fledge.builtin.github.pulls import checkout_head, ci_verdict, review_verdict
from fledge.builtin.harnesses import ClaudeCode
from fledge.builtin.triggers import LinearIssues
from fledge.git import clone_repo

REPO = "owner/name"

FIX = """\
Fix this bug in the repository in the current working directory.

{work.ref}: {work.title}
{work.url}

{work.body}

1. Find the cause. Read the code the report points at before changing anything.
2. Write a test that fails because of the bug.
3. Fix the cause, not the symptom, and keep the change to what the fix needs.
4. Run the project's checks and commit your work on the current branch.

Do not push and do not open a pull request yet: you will be asked to. End with
a short summary of the cause and the fix.
"""

fixer = Agent("fixer", ClaudeCode())


class _Head(BaseModel):
    sha: str


class _Pull(BaseModel):
    state: Literal["open", "closed"]
    head: _Head


class _Review(BaseModel):
    state: str
    commit_id: str


_REVIEWS = TypeAdapter(list[_Review])


def _head_approved(client: httpx.Client, pr: PullRequest) -> bool:
    """Whether the pull request is open with an approval of its latest commit.

    An approval of an earlier commit does not count, so a push after an
    approval has to be approved again.
    """
    path = f"/repos/{REPO}/pulls/{pr.number}"
    response = client.get(path)
    response.raise_for_status()
    pull = _Pull.model_validate_json(response.content)
    return pull.state == "open" and any(
        review.state == "APPROVED" and review.commit_id == pull.head.sha
        for page in api.get_pages(client, f"{path}/reviews", {})
        for review in _REVIEWS.validate_json(page)
    )


@wait
def approved(ctx: WaitContext, pr: PullRequest) -> Verdict:
    """Passes when the latest commit is approved and its checks pass.

    Until it is approved, the feedback is new reviews and comments, and
    failing checks.
    """
    with api.client(api.token()) as client:
        if _head_approved(client, pr):
            return ci_verdict(client, pr, ctx.started_at, datetime.now(UTC))
        return review_verdict(client, pr, ctx.since, ctx.record_merge)


@workflow(trigger=LinearIssues(team="ENG", label="Bug", repo=REPO))
def linear_bug_fixes(run: Run) -> None:
    repo = clone_repo(run.work.repo_url)
    fixer.prompt(FIX.format(work=run.work), repo)

    pr = open_pull_request(fixer, repo, draft=True)
    for feedback in until(checks_green(pr), max_rounds=5):
        fixer.prompt(feedback, repo)
        push(fixer, pr)
    mark_ready(pr)

    # If the pull request is closed without merging, the run is cancelled.
    for feedback in until(approved(pr), max_rounds=20):
        fixer.prompt(feedback, repo)
        push(fixer, pr)

    # A reviewer may have pushed to the branch before approving it, or merged
    # the pull request themselves, in which case there is no head to check out.
    if checkout_head(pr) is not None:
        merge(pr)
