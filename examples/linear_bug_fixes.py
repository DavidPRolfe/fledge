"""Fixes Linear bug tickets.

One run follows each unfinished issue of the Linear team that carries the Bug
label. An agent reproduces the bug in a failing test, fixes it and opens a
pull request. It then answers failing checks, reviews and comments until the
pull request is merged.

Add LINEAR_API_KEY to `.env` for the trigger.
"""

from fledge import Agent, Run, until, workflow
from fledge.builtin.github import (
    checks_green,
    mark_ready,
    merged,
    open_pull_request,
    push,
)
from fledge.builtin.harnesses import ClaudeCode
from fledge.builtin.triggers import LinearIssues
from fledge.git import clone_repo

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


@workflow(trigger=LinearIssues(team="ENG", label="Bug", repo="owner/name"))
def linear_bug_fixes(run: Run) -> None:
    repo = clone_repo(run.work.repo_url)
    fixer.prompt(FIX.format(work=run.work), repo)

    pr = open_pull_request(fixer, repo, draft=True)
    for feedback in until(checks_green(pr), max_rounds=5):
        fixer.prompt(feedback, repo)
        push(fixer, pr)
    mark_ready(pr)

    # If the pull request is closed without merging, the run is cancelled.
    for feedback in until(merged(pr), max_rounds=20):
        fixer.prompt(feedback, repo)
        push(fixer, pr)
