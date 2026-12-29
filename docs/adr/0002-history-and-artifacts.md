# 0002 — Keep one authoritative run history in Supabase PostgreSQL

Accepted for the MVP. This supersedes both the independent databases
and the later proposal to buffer writes locally during outages.

## Context

Manual and scheduled work share one history of runs and attempts.
[Local n8n](0005-local-n8n.md) requires database connectivity on the Mac. The iPhone only needs
published briefs.

## Decision

Cadence requires Supabase PostgreSQL, the sole source of run history.
The n8n Executions dashboard is the MVP interface for inspecting workflow
progress. Cadence’s persisted run and step records capture execution and
delivery state, including when an n8n execution is interrupted. A dedicated
CLI history view is deferred. The Mac can save briefs as local files.
Published briefs go to private Supabase Storage.

If the database is unreachable at startup, fail the request before
executing workflow steps. If a required database operation fails during
execution, stop further work and report the failure. Never assume a
previous delivery failed just because its history update failed.
Reconnection alone does not retry the work.

History holds references to artifacts and records attempts, outcomes and
deliveries. Keep original inputs, intermediate content, generated text
and snapshots of workflow state out of history. Preserve earlier failures
when an attempt succeeds. Concurrent triggers for an occurrence must
start at most one run, and concurrent updates must preserve every attempt.

Shortcuts has separate, read-only access to published briefs. Publication
ends Cadence's delivery responsibility. The phone creates the note.

## Alternatives and tradeoffs

One database avoids local database administration, synchronization and
archive management. The tradeoff is that an outage also blocks local
work. A failure during an outage can leave history incomplete, so the
caller or job runner must surface the error directly.

Direct reads avoid operating a separate Cadence API. They require narrow
client permissions and a reliable unattended authentication path. Verify
with the Mac off that a locked iPhone can pick up three accumulated briefs
with working links and no duplicates. Confirm that the phone cannot write
artifacts or read history. Revisit the access design if this fails.
