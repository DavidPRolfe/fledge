# fledge

[![CI](https://github.com/DavidPRolfe/fledge/actions/workflows/ci.yml/badge.svg)](https://github.com/DavidPRolfe/fledge/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A software factory you write in plain Python. Fledge picks up GitHub issues,
runs coding agents on them in containers, and follows each pull request until
it is merged. The workflow is a Python function, so the loops, branches and
gates are ordinary code.

[Website](https://fledge.sh) · [Docs](https://davidprolfe.github.io/fledge/) · [Examples](examples/)

## Quickstart

You need Docker with Compose, [uv](https://docs.astral.sh/uv/), a GitHub token
for the repository the agents will work on, and an Anthropic API key or Claude
subscription.

1. Clone fledge and generate a workflow for your repository:

   ```bash
   git clone https://github.com/DavidPRolfe/fledge.git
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

[Get started](https://davidprolfe.github.io/fledge/) covers token permissions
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
[add a reviewer agent or a test gate](https://davidprolfe.github.io/fledge/workflows),
give the agent a database to work against, or merge low-risk changes without a
person, as [`examples/jev_automerge.py`](examples/jev_automerge.py) does.

## How it works

```mermaid
flowchart LR
    you([You])
    github[GitHub]

    subgraph fledge[fledge serve]
        direction TB
        web[Web view and API]
        engine[Workflow engine]
    end

    containers[Step containers<br/>agents, steps, checks]
    db[(Postgres)]

    you -- watch, steer --> web
    you -- review, merge --> github
    github -- issues, CI, reviews --> engine
    engine -- start --> containers
    containers -- push, open PR --> github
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
- **Claude Code and Codex.** Agents run through thin adapters, on an API key
  or the subscription you already have.
- **Extensions are plain Python.** Steps, checks, triggers and agent adapters
  live next to the workflows that use them.

## Documentation

- [What's fledge?](https://davidprolfe.github.io/fledge/what-is-fledge): the pieces and what you can change.
- [Workflows](https://davidprolfe.github.io/fledge/workflows): agents, gates, pull requests and sandboxes.
- [Extending](https://davidprolfe.github.io/fledge/extending): custom steps, checks, harnesses and triggers.
- [Reference](https://davidprolfe.github.io/fledge/reference): settings, credentials, CLI and HTTP API.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the development setup and how to
run fledge from your checkout.

## License

[MIT](LICENSE)
