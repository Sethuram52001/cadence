# Cadence

Cadence is a personal automation engine for everyday routines and
continuous learning. Its first workflow, the Technology Brief, turns a
recent article export into a short overview with optional details and
links to the original sources.

## Technology Brief

[Prepare an article export](docs/article-export.md) and configure the
provider authorized to receive it. The initial daily model is GPT-6
Luna through the [Codex CLI](docs/codex.md). See the [AI guardrails](docs/ai-guardrails.md)
for validation, batching, and retries.

With the project environment active, run a brief from the repository root.

```sh
python3 -m cadence .cadence/daily.json --output .cadence/brief
```

[Run the brief through Temporal](docs/temporal-integration.md) to use a
worker, PostgreSQL run history, and local file publication.
[Publish a saved brief for Apple Notes](docs/apple-notes.md) to try iPhone pickup.

## Product and architecture

- [Product vision](docs/product/vision.md)
- [MVP requirements](docs/specs/product-requirements.md)
- [Python, the local daemon and on-demand jobs](docs/adr/0001-workflow-execution.md)
- [Run history and artifact storage](docs/adr/0002-history-and-artifacts.md)
- [Portable AI integration and model selection](docs/adr/0003-model-selection.md)
- [Remote hosting and cost controls](docs/adr/0004-remote-hosting.md)

## Development

Development and CI use the [pinned Python version](.python-version).
With pyenv and [uv](https://docs.astral.sh/uv/) installed, set up the
project from the repository root.

```sh
pyenv install -s
uv sync --locked
source .venv/bin/activate
make verify
```

With Node.js 22 or later installed, `make verify` also runs the offline
iPhone authentication simulations. CI requires these checks.

See [AGENTS.md](AGENTS.md) for the development workflow and what belongs in Git.

[MIT license](LICENSE)
