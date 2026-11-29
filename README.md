# fledge

An open source, modular software factory. It picks up engineering work such as
tickets, runs coding agents on it in containers, and takes the result through
a pull request to merge, with people able to watch and steer.

Status: early MVP. It runs locally on Docker. The design, including what is
deliberately left out, is in [doc/architecture.md](doc/architecture.md).

## How it works

- A **workflow** is a Python function in your `workflows/` directory, with a
  **trigger** that polls for work. The built-in trigger watches GitHub issues
  that carry a label.
- Each ticket becomes a **run**. The workflow calls **steps**, which run in
  their own containers, and **agents**: a coding agent CLI (Claude Code or
  Codex) with a session that lasts the whole run.
- `until(check)` loops until a check passes (an agent approves, CI is green,
  the pull request is merged), handing the check's feedback to an agent each
  round.
- A web view shows runs, and lets you launch them, send guidance to the
  agents, and cancel.

## Running it locally

You need Docker with Compose, and a GitHub token for the target repository
that can read issues, push branches, open and update pull requests, and read
checks. For a fine-grained token: Contents read/write, Issues read, Pull
requests read/write, Checks read, Commit statuses read, Actions read.

1. Write a workflow. This one has a Claude Code agent implement each issue
   labelled `fledge`, open a draft pull request, and fix CI failures and
   review comments until it is merged:

   ```bash
   uv run fledge init --repo owner/name
   ```

2. Create `.env`:

   ```
   GITHUB_TOKEN=...
   ANTHROPIC_API_KEY=...
   ```

   To use a Claude Pro or Max subscription instead, set
   `CLAUDE_CODE_OAUTH_TOKEN` to the output of `claude setup-token` and leave
   out `ANTHROPIC_API_KEY`. For Codex, add `CODEX_API_KEY` and append it to
   `FLEDGE_STEP_SECRETS` (default
   `GITHUB_TOKEN,ANTHROPIC_API_KEY,CLAUDE_CODE_OAUTH_TOKEN`), the list of
   variables passed to step containers. Agent credentials must be environment
   variables; a login in `~/.claude` or `~/.codex` is not seen.

3. Start it, then open http://localhost:8000:

   ```bash
   docker compose up --build
   ```

   If your Docker socket is not at `/var/run/docker.sock`, set
   `DOCKER_SOCKET` to its path.

## Using it

- **Launch:** label an issue, or name issues yourself (also possible from the
  web view):

  ```bash
  uv run fledge submit --workflow tickets 12 14 15
  ```

- **Steer:** type into the guidance box on the run page, or comment on the
  issue. Agents receive guidance when their current turn ends. Pull request
  review comments from the `GITHUB_TOKEN` account are ignored, so if the token
  is your own, steer through the issue or the guidance box.
- **Cancel:** the cancel button on the run page. There is no retry; launch the
  ticket again.

## Writing workflows

A reviewer agent on Codex must approve the change before the pull request is
opened and after each round of human review; both agents run next to a
Postgres service.

```python
# workflows/reviewed.py
from fledge import Agent, Repo, Run, Sandbox, Service, until, workflow
from fledge.git import clone_repo
from fledge.github import (
    GitHubIssues,
    checks_green,
    mark_ready,
    merged,
    open_pull_request,
    push,
)
from fledge.harnesses import ClaudeCode, Codex

IMPLEMENT = """\
Resolve this ticket: {work.title}
{work.url}

{work.body}

Commit your work on the current branch. Do not push.
"""

REVIEW = """\
Review the uncommitted and committed changes on the current branch against
its base. Approve only if they resolve the ticket and the tests pass.
"""

dev = Sandbox(
    services=[
        Service(
            name="postgres",
            image="postgres:17",
            env={"POSTGRES_PASSWORD": "fledge"},
            ready_port=5432,
        )
    ],
    env={"DATABASE_URL": "postgresql://postgres:fledge@postgres/postgres"},
)

implementer = Agent("implementer", ClaudeCode(), sandbox=dev)
reviewer = Agent("reviewer", Codex(), sandbox=dev)


def agent_review(repo: Repo) -> None:
    for feedback in until(reviewer.approves(REVIEW, repo), max_rounds=3):
        implementer.prompt(feedback, repo)


@workflow(trigger=GitHubIssues(repo="owner/name", label="fledge"))
def reviewed(run: Run) -> None:
    repo = clone_repo(run.work.repo_url)
    implementer.prompt(IMPLEMENT.format(work=run.work), repo)
    agent_review(repo)

    pr = open_pull_request(implementer, repo, draft=True)
    for feedback in until(checks_green(pr), max_rounds=5):
        implementer.prompt(feedback, repo)
        push(implementer, pr)
    mark_ready(pr)

    for feedback in until(merged(pr), max_rounds=20):
        implementer.prompt(feedback, repo)
        agent_review(repo)
        push(implementer, pr)
```

Fledge runs a workflow by calling the function again from the top each time
the run can advance, replaying the recorded result of every call already made.
So:

- **The body must be deterministic.** No I/O, clock or randomness outside
  steps and checks.
- **Don't catch `BaseException` or use a bare `except:`.** It would swallow
  the suspension Fledge raises. `except Exception` is fine.
- **Steps, checks and harnesses are defined at module level**, so step
  containers can import them. Agents in one run need distinct names.
- **Step arguments and results are JSON-serialisable and annotated**:
  built-in types, dataclasses and Pydantic models.

Custom steps, checks, harnesses and triggers live in the workflows directory
too; their interfaces are in section 3 of the
[architecture doc](doc/architecture.md). Editing workflows needs a restart,
not an image rebuild. Extra libraries or CLIs go in an image built `FROM` the
fledge image, set as `FLEDGE_IMAGE`.

## Development

Requires [uv](https://docs.astral.sh/uv/), Python 3.13, a local Postgres
(override with `FLEDGE_TEST_DATABASE_URL`) and, for the runner tests, a
Docker daemon.

```bash
uv sync
uv run pre-commit install --hook-type pre-commit --hook-type pre-push
uv run pre-commit run --all-files && uv run pytest
```

Coding rules are in [AGENTS.md](AGENTS.md).

### Running fledge from your checkout

The control plane runs on your machine; steps still run in containers, using
your checkout's `src/`. Podman users can swap `docker` for `podman`.

1. Start Postgres and build the step image once:

   ```bash
   docker run -d --name fledge-postgres -p 127.0.0.1:5432:5432 -e POSTGRES_PASSWORD=fledge -e POSTGRES_DB=fledge postgres:17
   ```

   ```bash
   docker build -t fledge:dev .
   ```

2. Create `.env.dev` next to `.env`. On Podman, use
   `host.containers.internal` and network `podman` instead.

   ```
   DATABASE_URL=postgresql://postgres:fledge@localhost:5432/fledge
   FLEDGE_API_URL=http://host.docker.internal:8000
   FLEDGE_DOCKER_NETWORK=bridge
   FLEDGE_STEP_SOURCE_DIR=src
   ```

3. Run it, and open http://localhost:8000:

   ```bash
   uv run --env-file .env --env-file .env.dev fledge serve --host 127.0.0.1
   ```

After a code change, restart `fledge serve`. Rebuild the image only when
`pyproject.toml`, `uv.lock` or the `Dockerfile` change.
