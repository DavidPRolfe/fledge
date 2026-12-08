# fledge

[![CI](https://github.com/fledge-factory/fledge/actions/workflows/ci.yml/badge.svg)](https://github.com/fledge-factory/fledge/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A software factory you write in plain Python. Fledge picks up tickets, runs
coding agents on them in containers, and follows each change until it is
merged. The workflow is a Python function, so the loops, branches and gates
are ordinary code.

GitHub issues and pull requests, Linear issues, Claude Code and Codex work out
of the box.
Each of them sits behind an extension point, so the factory fits the systems
you already run: if your tickets live in Jira, you add a Jira trigger.

[Website](https://fledge.sh) · [Docs](https://fledge-factory.github.io/fledge/) · [Examples](examples/)

## Quickstart

The quickest way in uses the built-in GitHub trigger and Claude Code. You need
Docker with Compose, [uv](https://docs.astral.sh/uv/), a GitHub token for the
repository the agents will work on, and an Anthropic API key or Claude
subscription.

1. Clone fledge and generate a workflow for your repository:

   ```bash
   git clone https://github.com/fledge-factory/fledge.git
   cd fledge
   uv run fledge init --repo owner/name
   ```

2. Create `.env`:

   ```
   GITHUB_TOKEN=...
   ANTHROPIC_API_KEY=...
   ```

3. Start fledge, then open http://localhost:8000:

   ```bash
   docker compose up --build
   ```

4. Add the `fledge` label to an issue. Within 30 seconds a run appears in the
   web view, with a live log of what the agent is doing. It ends with a pull
   request for you to review and merge.

[Get started](https://fledge-factory.github.io/fledge/) covers token permissions
and using a Claude subscription in place of an API key.

## The workflow

`fledge init` writes `workflows/tickets.py`. This is the whole process:

```python
implementer = Agent("implementer", ClaudeCode())


@workflow(trigger=GitHubIssues(repo="owner/name", label="fledge"))
def tickets(run: Run) -> None:
    repo = clone_repo(run.work.repo_url)
    implementer.prompt(IMPLEMENT.format(work=run.work), repo)

    # If CI is still failing after 5 fixes, the run fails.
    pr = open_pull_request(implementer, repo, draft=True)
    for feedback in until(checks_green(pr), max_rounds=5):
        implementer.prompt(feedback, repo)
        push(implementer, pr)
    mark_ready(pr)

    # If the pull request is closed without merging, the run is cancelled.
    for feedback in until(merged(pr), max_rounds=20):
        implementer.prompt(feedback, repo)
        push(implementer, pr)
```

Edit it and run `docker compose restart fledge`. From here you can
[add a reviewer agent or a test gate](https://fledge-factory.github.io/fledge/workflows),
give the agent a database to work against, or merge low-risk changes without a
person, as [`examples/jev_automerge.py`](examples/jev_automerge.py) does.

## How it works

```mermaid
flowchart LR
    you([You])
    tickets[Ticket source]
    host[Code host]

    subgraph fledge[fledge serve]
        direction TB
        web[Web view and API]
        engine[Workflow engine]
    end

    containers[Step containers<br/>agents, steps, checks]
    db[(Postgres)]

    you -- watch, steer --> web
    you -- review, merge --> host
    tickets -- work items, comments --> engine
    host -- CI, reviews --> engine
    engine -- start --> containers
    containers -- push, open PR --> host
    engine <--> db
```

- **One process and Postgres.** `fledge serve` polls triggers, advances runs,
  starts containers and serves the web view. It runs on your own
  infrastructure.
- **A container per step.** Every step and agent turn runs in its own
  short-lived container. A run's containers share a workspace holding the
  cloned repository and each agent's session.
- **Runs advance by replay.** Fledge calls the workflow function again from
  the top and returns recorded results for the calls that already finished. A
  run resumes after a restart, and one waiting on CI or a reviewer holds no
  container, so a pull request can sit in review for days.
- **Gates are `until` loops.** A check passes or returns feedback: an agent's
  review, a test command, CI, or the pull request being merged. The loop body
  hands the feedback to an agent.

## Extension points

Everything a workflow touches is a small Python interface. Your
implementations live next to the workflows that use them.

| Part | Built in | Add your own |
| --- | --- | --- |
| [Triggers](https://fledge-factory.github.io/fledge/extending#triggers) | GitHub issues with a label, GitHub pull requests with passing checks, Linear issues with a label | Any system you can poll for work: Jira, a queue |
| [Harnesses](https://fledge-factory.github.io/fledge/extending#harnesses) | Claude Code, Codex, on an API key or a subscription | Any coding agent CLI that runs headless |
| [Steps](https://fledge-factory.github.io/fledge/extending#steps) | Clone, push, open, comment on and merge a pull request | Any Python function, run in its own container |
| [Checks](https://fledge-factory.github.io/fledge/extending#checks) | CI green, an agent's approval, a command exiting 0, merged | Anything that passes or returns feedback |
| [Sandboxes](https://fledge-factory.github.io/fledge/workflows#sandboxes) | The bundled image | Databases and other services next to the agent, your own toolchain image |

## Documentation

- [What's fledge?](https://fledge-factory.github.io/fledge/what-is-fledge): the pieces and what you can change.
- [Workflows](https://fledge-factory.github.io/fledge/workflows): agents, gates, pull requests and sandboxes.
- [Extending](https://fledge-factory.github.io/fledge/extending): custom steps, checks, harnesses and triggers.
- [Reference](https://fledge-factory.github.io/fledge/reference): settings, credentials, CLI and HTTP API.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the development setup and how to
run fledge from your checkout.

## License

[MIT](LICENSE)
