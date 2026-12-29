# Daily Technology Brief on macOS

Use this after the live n8n run has succeeded with Supabase. Keep the same
checkout, Python environment, Codex CLI login, Docker Desktop, feed configuration
and private files under `.cadence/n8n-supabase`. The Supabase CA file must
remain available at the path in the private connection settings.

## Enable once

Wait for any running brief to finish. Run the following from the repository
root in Terminal while signed in to your Mac.

```sh
.venv/bin/python -m cadence.n8n.daemon install
.venv/bin/python -m cadence.n8n.daemon status
tail -30 .cadence/n8n-supabase/daily.log
```

Enter the cadence_worker password, Supabase publishable key and publisher
password at the hidden prompts. Cadence checks the database role and publisher
sign-in before saving the three values in the login Keychain under
`cadence.daily-brief`. Existing Docker secrets remain in the private directory.

Installation briefly stops the dedicated editor and replaces the live parent
workflow with the repository version. Export any edits made in the UI first.
The child workflow and Supabase tables stay in place. The LaunchAgent starts
the worker at login. Look for `Cadence ready` and the first eligible date.
The first run is the next 08:00 in Asia/Kolkata.

## Check a run

Run `.venv/bin/python -m cadence.n8n.daemon health` to check the LaunchAgent
and worker readiness, the dedicated Docker container, local n8n, Supabase,
and the LaunchAgent's Codex prerequisites. Worker readiness is available
after the updated worker starts. The checks leave the stack running as
found. Codex authentication is verified during a real run. Storage access
can be verified by reading a recent published brief.

The n8n schedule triggers ingest, generation through Luna and private Storage
publication. The Mac must be logged in with network and Keychain access.
The LaunchAgent starts a fresh Python process for each scheduled run.
Update the checkout between runs. Restart an already loaded LaunchAgent
between runs to pick up changes to the scheduler itself.
After a missed trigger, startup or wake checks today's queue and can request
today's run. Earlier days are skipped. The feed window ends at 08:00 IST.
Cadence filters out story links from the last two daily briefs. If no eligible
stories remain, ingest fails and no note is published.

Open [n8n Executions](http://127.0.0.1:15680) to inspect the parent
workflow and its child executions. Check the worker log for Storage
readback. Use the persisted run and step records if the workflow outcome
and delivery outcome differ. A dedicated CLI history view is deferred.
Apple Notes pickup runs independently on the iPhone.
If the Mac wakes after pickup, run the Shortcut again after publication.

A local dated marker prevents automatic retries after a failure. Check the
queue, run history and Storage before attempting recovery. A failed credential
check or unavailable database can leave an n8n execution waiting.

Use the n8n request ID printed by the worker to inspect its queue entries.

```sh
.venv/bin/python -m cadence.n8n.inspect_run daily-YYYY-MM-DD
```

The command reads step status, enqueue times and callback acknowledgements
from Supabase. Open the reported child execution in n8n and follow its
parent link. When a saved artifact links the queue to a Cadence occurrence,
the command also reports its delivery state. Compare it with the worker
log or the dated Storage object when investigating publication.

If a step is past the workflow wait window, check the child execution
and worker log. A running step may still be active. A missing callback
acknowledgement can mean that n8n received it and the response was lost.
If a saved successful step has an already queued successor, the worker
can continue with that successor. Otherwise review the execution before
resending a callback or attempting recovery. Restoring database access
does not start recovery.

## Retry an expired request that never started

Use this only for today's scheduled brief if the worker stopped before
claiming ingest. The command checks for an expired n8n child execution
by checking that the queue row is past its wait window and that the
associated child execution stopped unsuccessfully. It keeps the original
08:00 IST occurrence and dated Storage destination while submitting a
fresh n8n request.
The earlier execution and queue evidence remain available for inspection.

```sh
.venv/bin/python -m cadence.n8n.retry_unclaimed
```

If there is already a Cadence run, inspect its state before taking action.
Use saved-brief recovery for interrupted publication.
If a replacement webhook's outcome is uncertain, use the new request
ID from the worker log with `inspect_run`. Check its state in n8n before
trying again.

The live worker still processes attempt 1 for each action. This command
recovers an unclaimed request by starting a fresh n8n execution.

## Recover a saved brief

Use the Cadence occurrence ID printed by the worker, which includes the
workflow ID and scheduled instant. This differs from the n8n request ID
used to inspect the queue.

```sh
.venv/bin/python -m cadence.n8n.recovery 'WORKFLOW_ID:SCHEDULED_INSTANT'
```

Recovery checks the generation record, saved draft and dated Storage
object. Exact readback can confirm delivery even if the earlier run
lost its acknowledgement. If the object is missing, verify its absence
through a Storage identity that can list the briefs or through the
Supabase dashboard. Then repeat the command with `--confirmed-absent`
to allow an upload attempt. Conflicting content or unreadable state
requires investigation. Upload recovery requires the draft's integrity
receipt, saved alongside new briefs. Older drafts can confirm an exact
Storage match and require manual investigation if the object is absent.
Use n8n Executions to inspect the original workflow outcome.

## Manage the worker

Use `.venv/bin/python -m cadence.n8n.daemon` followed by one command.

- `status` reports whether launchd has loaded the agent. Check the log for readiness.
- `credentials` checks and replaces the Keychain values.
- `stop` unloads the agent until login and stops the dedicated n8n container.
- `disable` also keeps the agent disabled across logins.
- `start` enables and loads the installed agent again.

Stop only between runs. The scheduled trigger remains published in n8n.
Starting the same container independently while the agent is disabled can
queue actions without a worker.
