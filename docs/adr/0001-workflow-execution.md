# 0001 — Run Python workflows locally and on demand

Updated by [0005 — Local n8n](0005-local-n8n.md). n8n now orchestrates the local brief.

## Context

An 8 AM brief must run while the Mac is off. Other work can wait until
the Mac wakes. Both paths use the same workflow definitions, permissions
and [required Supabase database](0002-history-and-artifacts.md).

## Decision

Use Python for the workflow code, macOS CLI, daemon, remote jobs and
prototypes. Python makes it easy to experiment with AI integrations.
Revisit Go if measurements show a bottleneck in speed or concurrency.

| Trigger | Owner | Behavior |
| --- | --- | --- |
| Manual request | Local daemon | Once accepted, the run survives closing the terminal. |
| Local schedule | Local daemon | Check for overdue work on startup and wake. Fail if the database is unreachable. |
| Remote schedule | External scheduler | Start an on-demand job that saves results, records the outcome and exits. |

The CLI can start an enabled daemon for a manual request. It respects an
explicitly disabled daemon. Only local schedules support **Run early**.
The Mac never replays a remote occurrence. See the [scheduling examples](../specs/product-requirements.md#scheduled-work).

## Alternatives and tradeoffs

Periodic checks would simplify local process management. A persistent
daemon gives manual requests and scheduled work a common owner and can
finish a run after the CLI exits. Recovery after restart depends on
access to the shared history.

An always-on remote worker would simplify continuous coordination but
would sit idle between briefs. On-demand jobs introduce startup delay.
Measure that delay against an agreed target before accepting the schedule.

## Evidence needed for Temporal

Prototype Temporal before choosing between it and a small Cadence scheduler.
Test a local task due at 8 AM when the Mac wakes at noon with database
access. Record both times and run once. Separately verify remote
publication with the Mac off and recovery from a restart during a delivery
retry without regenerating the brief. Compare operating cost and setup effort.
