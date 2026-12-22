# Run the Technology Brief through Temporal

A separate worker runs the existing brief generator. The CLI submits an
already-due occurrence and can exit once Temporal accepts it. The worker
claims the occurrence in PostgreSQL before generation, records scheduled
and actual start times, and saves and publishes the brief to files.

Temporal coordinates execution and bounded retry. Cadence keeps its
authoritative run record in PostgreSQL. Temporal receives the workflow
ID and scheduled instant. The worker reads the export locally, and
PostgreSQL stores an artifact reference. Brief text stays in the output
directory. An atomic hard link publishes each artifact once and lets the
worker reconcile a lost acknowledgment on retry.

## Setup

Install the optional dependencies with
`uv sync --locked --extra temporal-prototype`. Start a reachable Temporal
server. For local testing, the [Temporal CLI](https://docs.temporal.io/cli)
can start a development server with `temporal server start-dev`.
Apply [migration 001](../migrations/001_execution_history.sql) with your
database migration role. Give the worker role usage on schema `cadence`
and select, insert and update access to `cadence.execution_runs`. Set
`CADENCE_DATABASE_URL` through your local environment or secret store.
MVP deployments use the shared Supabase PostgreSQL database. The
disposable test uses an isolated PostgreSQL instance.

Use a trusted export with exactly one provider and a `workflow.id` that
matches the worker's workflow ID. For the daily brief, choose the
authorized Codex CLI model `gpt-6-luna` and configure the
[dedicated login](codex.md). Give this worker a private output directory.
Use a distinct task queue when workers have different workflow inputs.

```sh
.venv/bin/python3 -m cadence.temporal_cli worker daily-tech-brief \
  .cadence/daily.json --output .cadence/temporal-briefs
```

In a second terminal, submit a due instant with its time zone. Add
`--wait` to wait for completion and use `status` to read the SQL record.

```sh
.venv/bin/python3 -m cadence.temporal_cli submit daily-tech-brief \
  --scheduled-at 2026-12-20T08:00:00+00:00
.venv/bin/python3 -m cadence.temporal_cli status daily-tech-brief \
  --scheduled-at 2026-12-20T08:00:00+00:00
```

Use `--address`, `--namespace` and `--task-queue` before the command
when overriding the defaults. The defaults target the local Temporal
development server. This entry point accepts due occurrences. It leaves
automatic scheduling, source capture, and daemon startup to later work.

## Verification

`make verify` runs the offline suite. The optional integration check
starts disposable Temporal and PostgreSQL services and exercises the
worker, submit and status entry points. It requires `initdb`,
`postgres`, `pg_isready` and `psql` on PATH, plus access to download
the Temporal development server. For routine integration verification
use a synthetic export with a single fake provider.

```sh
.venv/bin/python3 -m tools.temporal_integration .cadence/synthetic-single-provider.json
```

The check proves that an unreachable PostgreSQL instance prevents
generation, that an explicit resubmission can succeed once history is
available, and that duplicate submission yields one file and one
published run. The separate [execution prototype](execution-prototype.md)
checks worker replacement during publication retry. Hosted Temporal,
managed Supabase connectivity and storage publication have separate
deployment and verification work.
