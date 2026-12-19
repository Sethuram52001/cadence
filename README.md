# Cadence

A personal automation engine for everyday routines and continuous learning.

Cadence is in early development. There is no runnable CLI yet.
Read the [product vision](docs/product/vision.md) for the intended scope.
The [MVP requirements](docs/specs/product-requirements.md) describe the
expected behavior and acceptance examples.

## Architecture decisions

- [Python, the local daemon and on-demand jobs](docs/adr/0001-workflow-execution.md)
- [Run history and artifact storage](docs/adr/0002-history-and-artifacts.md)
- [Portable AI integration and model selection](docs/adr/0003-model-selection.md)
- [Remote hosting and cost controls](docs/adr/0004-remote-hosting.md)

## Development

Run `make verify` with Git and Make to check repository hygiene.
See [AGENTS.md](AGENTS.md) for the development workflow and what belongs in Git.

[MIT license](LICENSE)
