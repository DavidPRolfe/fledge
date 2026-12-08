---
title: Get started
nav_order: 1
---

# Get started

Fledge is an open source software factory. Point it at a repository and it
turns issues into pull requests: coding agents implement each issue in
containers, fix CI failures and review comments, and keep going until the pull
request is merged. The process is a Python function you can read and change.

This page takes one GitHub issue to a pull request on your machine.

## Before you start

You need:

- Docker with Compose, and [uv](https://docs.astral.sh/uv/).
- A GitHub repository for the agents to work on.
- A GitHub token for that repository. For a fine-grained token, grant
  Contents and Pull requests read/write, and Issues, Checks, Commit statuses
  and Actions read.
- An Anthropic API key, or a Claude Pro or Max subscription.

## Create a workflow

Clone fledge and generate a workflow for your repository:

```bash
git clone https://github.com/fledge-factory/fledge.git
cd fledge
uv run fledge init --repo owner/name
```

This writes `workflows/tickets.py`. It implements each issue labelled
`fledge`, opens a draft pull request, and handles CI failures and review
comments until the pull request is merged.

## Add credentials

Create `.env` next to `compose.yaml`:

```
GITHUB_TOKEN=...
ANTHROPIC_API_KEY=...
```

To use a Claude subscription, set `CLAUDE_CODE_OAUTH_TOKEN` to the output of
`claude setup-token` in place of `ANTHROPIC_API_KEY`.

## Start fledge

```bash
docker compose up --build
```

Open <http://localhost:8000>. If your Docker socket is not at
`/var/run/docker.sock`, set `DOCKER_SOCKET` to its path first.

## Run your first issue

Create an issue in your repository and add the `fledge` label. A small,
well-scoped change works best for a first run:

```
Title: Add contribution guidance to the README

Add a Contributing section explaining how to propose a change and open a
pull request. Keep the change limited to documentation.
```

Within 30 seconds a run appears in the web view. Open it to follow along:

1. `clone_repo` clones the repository onto a new branch.
2. `implementer` works on the issue. The agent's activity streams into the
   event log.
3. The agent pushes and opens a draft pull request.
4. `checks_green` waits for CI. If a check fails or the branch conflicts with
   its base, the agent gets the failure and pushes a fix.
5. `mark_ready` takes the pull request out of draft.
6. `merged` waits for you.

Review the pull request on GitHub as you would any other. Comments and
requested changes go back to the agent, which pushes fixes. Merge the pull
request when you are happy with it, and the run completes.

## Next steps

- [What's fledge?](what-is-fledge.md) explains the pieces and what you can
  change.
- [Workflows](workflows.md) shows how to add a reviewer agent, a test gate or
  a database for the agent to use.
- [Runs](runs.md) covers starting, steering and cancelling.
