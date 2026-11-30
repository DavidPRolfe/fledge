# fledge

An open source, modular software factory. It picks up engineering work such as
GitHub issues, runs coding agents on it in containers, and takes the result
through a pull request to merge, with people able to watch and steer. The
process is a Python function you can read and change.

## Getting started

You need Docker with Compose, [uv](https://docs.astral.sh/uv/), a GitHub token
for the repository the agents will work on, and an Anthropic API key.

1. Generate a workflow for your repository:

   ```bash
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

4. Add the `fledge` label to an issue. A run appears in the web view and ends
   with a pull request for you to review and merge.

[Get started](https://davidprolfe.github.io/fledge/) walks through this in
full, including token permissions and using a Claude subscription.

## Documentation

Documentation is at <https://davidprolfe.github.io/fledge/>:

- [Get started](https://davidprolfe.github.io/fledge/): take one issue to a pull request.
- [What's fledge?](https://davidprolfe.github.io/fledge/what-is-fledge): the pieces and what you can change.
- [Workflows](https://davidprolfe.github.io/fledge/workflows): agents, gates, pull requests and sandboxes.
- [Runs](https://davidprolfe.github.io/fledge/runs): launching, following, steering and cancelling.
- [Extending](https://davidprolfe.github.io/fledge/extending): custom steps, checks, harnesses and triggers.
- [Reference](https://davidprolfe.github.io/fledge/reference): settings, credentials, CLI and HTTP API.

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

## License

[MIT](LICENSE)
