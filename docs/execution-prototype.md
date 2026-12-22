# Execution engine prototype

The Technology Brief CLI remains the entry point for generating a brief.
The [Temporal integration](temporal-integration.md) also runs the
brief from a separate worker with PostgreSQL history and local file
publication. This prototype guide covers the earlier controlled-clock
experiment with fake history and delivery.

`cadence.execution.ExecutionEngine` admits a due local occurrence by its
workflow ID and scheduled instant. The history store must claim that
occurrence atomically before generation. The run records scheduled and
actual start times and keeps an artifact reference for publication.
A history outage fails the request. A later explicit request can try
again after access is restored.

The runner records a pending publication before contacting the
destination. A replacement worker checks the destination by run ID.
Known success marks the run published. Known absence allows a retry
using the saved artifact. An unknown outcome stops the retry. The
destination must deduplicate publication by the same run ID, and the
history store must compare and update atomically.

## Run the checks

The reference runner and its five offline tests use no network services.

```sh
make verify
```

To exercise Temporal, sync the optional dependency and run the local probe.

```sh
uv sync --locked --extra temporal-prototype
.venv/bin/python3 -m tools.temporal_probe
```

The probe downloads a development server into a temporary directory
and starts it on loopback. Expected failures appear in the activity
logs. The probe uses an in-memory history substitute and shuts down
one worker while keeping the Temporal server running. The replacement
worker resumes the publication activity, verifies the saved handoff
and completes the same run. It also checks a history outage and a
duplicate wake-up request.

## What the experiment establishes

The reference runner demonstrates local occurrence claims and
reconciliation without a separate service. It needs a caller to
dispatch work and arrange retries. Temporal adds a server, task queue
and worker lifecycle. It schedules the bounded activity retry across
worker replacement and still needs Cadence's history claim, artifact
storage and destination reconciliation. See the
[Temporal Python SDK guide](https://docs.temporal.io/develop/python).

This probe uses one worker at a time and simulates a lost acknowledgment.
The development server and fake history live only for the duration of the
probe. Hosted cost, process-kill recovery, server restarts, a real
Supabase store, daemon wake-up and remote operation with the Mac off
remain to be evaluated. The orchestration decision remains open.
