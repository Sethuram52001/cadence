# 0005 — Run the daily brief with local n8n

Accepted for the current MVP. This settles orchestration in
[0001](0001-workflow-execution.md) and defers the remote deployment in
[0004](0004-remote-hosting.md).

## Decision

Run n8n on the Mac. Define the daily trigger, manual webhook and ordered
actions in [TypeScript](../../n8n/workflows.ts). The parent calls a shared
child for each action. The child enqueues work, waits for a callback and
reads the persisted outcome. Both workflows are required.

The [Python worker](../../cadence/n8n/worker.py) collects feeds, generates
the brief and publishes it. Supabase holds n8n's internal state in the
`n8n` schema and Cadence's queue and run history in the `cadence` schema.
The iPhone picks up published briefs from private Storage independently.

## Consequences

The Mac can use the existing Codex CLI login. It must be logged in and
awake for on-time delivery. The [daemon](../unattended.md) checks for a
missed occurrence on startup or wake. A late brief may miss iPhone pickup.
Temporal remains an experiment. Revisit remote execution if the brief
must arrive while the Mac is off.
