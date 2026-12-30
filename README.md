# Cadence

Cadence is a personal automation engine for everyday routines and
continuous learning. Its first workflow, the Technology Brief, turns a
recent article export into a short overview with optional details and
links to the original sources.

## Technology Brief

[Collect RSS or Atom feeds](docs/article-export.md#collect-publisher-feeds) or
[prepare an article export](docs/article-export.md) and configure the
provider authorized to receive it. The initial daily model is GPT-6
Luna through the [Codex CLI](docs/codex.md). You can also configure an
[OpenAI-compatible endpoint](docs/compatible.md). See the [AI guardrails](docs/ai-guardrails.md)
for validation, batching, and retries.

With the project environment active, run a brief from the repository root.

```sh
python3 -m cadence .cadence/daily.json --output .cadence/brief
```

## Daily execution

[Local n8n](docs/adr/0005-local-n8n.md) schedules the brief at 08:00 IST.
The [workflow definitions](n8n/workflows.ts) coordinate the
[Python worker](cadence/n8n/worker.py) through the
[Supabase queue](migrations/003_n8n_queue.sql).
See [Mac setup and controls](docs/unattended.md) and
[Apple Notes pickup](docs/apple-notes.md).

The [Temporal experiment](docs/temporal-integration.md) and
[on-demand job](docs/daily-job.md) are separate execution paths. Remote scheduling is deferred. The Mac
must be awake and logged in for on-time generation. The iPhone can pick
up previously published briefs independently.

## Weekly Engineering Reads

[Weekly Engineering Reads](docs/weekly-engineering-reads.md) selects up to
five engineering articles from curated feeds each Saturday at 08:00 IST.
It uses the same n8n action workflow and Apple Notes pickup as the daily brief.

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
uv sync --locked --extra remote
source .venv/bin/activate
make verify
```

With Node.js 22 or later installed, `make verify` also runs the offline
iPhone authentication simulations. CI requires these checks.

The `remote` extra installs the PostgreSQL driver used by the local n8n
integration and its offline tests.

For workflow development, use Node.js 24 and run `npm --prefix n8n ci`
followed by `npm --prefix n8n test`. See [n8n development](n8n/README.md).

See [AGENTS.md](AGENTS.md) for the development workflow and what belongs in Git.

[MIT license](LICENSE)
