# Isolated n8n sandbox

Can an n8n workflow enqueue individual Python actions, resume from persisted
results, and distinguish a retryable failure from an uncertain outcome?
This disposable trial runs the ingest, generate and publish steps against
the synthetic Technology Brief fixture. Publication writes to the scratch
database.

## Run and review

Use Docker Desktop, Node with npm, and the Cadence Python environment with
the remote extra (`uv sync --locked --extra remote`). From the repository root:

```sh
sh tools/n8n_sandbox/run.sh start
```

The script builds and imports the workflow definitions and starts a foreground
worker. Open [the local editor](http://127.0.0.1:15678) once n8n is ready and
complete the local owner setup if prompted. Open **Cadence Prototype** and
inspect the workflow and its executions. The startup script replaces the
prototype definitions from source, so export any UI experiments you want to keep.

In a second terminal, run the four synthetic cases:

```sh
.venv/bin/python tools/n8n_sandbox/smoke.py
```

| Case | Expected outcome |
| --- | --- |
| Normal | One attempt each for ingest, generate and publish |
| Transient | Generation succeeds on the second attempt |
| Contract | Generation stops on the first attempt |
| Silent | n8n continues at its deadline using the stored generation result |

All four cases passed on n8n 3.7.6. In the current local editor, the
parent executions are 5 (normal), 9 (transient), 13 (contract error), and
16 (silent). The smoke test checks callback acknowledgement and verifies
that the published Markdown matches the saved generation result.

Stop the foreground worker with Ctrl-C, then run
`sh tools/n8n_sandbox/run.sh stop`. The Docker volumes retain trial rows and
editor state. Both host ports are bound to loopback.

## Scope

The trial uses scratch PostgreSQL, a fake provider, and a synthetic fixture.
It exercises the workflow definition, queue, callback, and artifact handoff.
Production scheduling, wake handling, launch agents, live Supabase and Apple
Notes delivery, and the UI-to-TypeScript round trip are separate milestones.
