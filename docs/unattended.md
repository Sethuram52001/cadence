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

The n8n schedule triggers ingest, generation and private Storage publication.
The Mac must be logged in with network and Keychain access.
The LaunchAgent starts a fresh Python process for each scheduled run.
Update the checkout between runs. Restart an already loaded LaunchAgent
between runs to pick up changes to the scheduler itself. For the wake
recovery update, run `.venv/bin/python -m cadence.n8n.daemon stop`, then
`.venv/bin/python -m cadence.n8n.daemon start` and check `daemon health`.
An older scheduler continues to alert on an interrupted handoff.

During the scheduled run and individual recovery checks, Cadence uses
`caffeinate -i` to prevent idle system sleep. The display can sleep.
The assertion ends when the worker finishes or exits, with a one-hour
limit. Closing the lid, forced sleep or a maintenance wake can still
interrupt work. Cadence does not wake a sleeping Mac at 08:00.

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

A dated launch marker prevents a second daily dispatch. A failed credential
check or unavailable database can leave an n8n execution waiting. Check the
queue, run history and Storage before attempting manual recovery.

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
can continue with that successor. For an interrupted scheduled
handoff, check the worker log for pending publication before intervening.
Restoring database access alone never retries a failed delivery.

## Resume an interrupted publication

With migration 004 installed, the scheduled worker writes a private
`results/daily-YYYY-MM-DD/.publish-pending` marker after saving the draft
and its receipt. It removes the marker when it claims the first publish
action. If interrupted in between, the LaunchAgent checks the handoff
after worker exit, on startup or wake, and about once a minute while
pending. It makes up to 40 checks per scheduler session for that day.
This covers the 30-minute n8n generation wait after a lost callback.

Only today's original scheduled request with a successful generation,
a matching draft and receipt, zero delivery attempts and a queued first
publish action can continue. Cadence claims that action, checks Storage
and accepts matching bytes without uploading. A missing-key response
allows a first create-only upload with exact readback. The original
occurrence, saved draft and any partial-success record are preserved.
No model or fresh workflow is invoked.

Conflicting content, an already claimed action, an ambiguous send or
an expired recovery window requires review. Check the log and n8n
Executions. If the n8n wait already expired, the execution may show
an error even when Storage readback succeeded. Use the saved-brief
procedure below before considering another upload.

## Failure alerts

To send alerts to macOS Notification Center, create the opt-in marker
from the repository root.

```sh
touch .cadence/n8n-supabase/notifications.enabled
```

Remove the marker to turn alerts off. The worker reports failed actions,
unconfirmed delivery, and queue or callback failures that need review.
Successful fallback and recovered callbacks stay quiet. A private receipt
under `.cadence/n8n-supabase/alert-receipts` prevents another send for the
same workflow, occurrence and step, including after a lost acknowledgement.
Notification Center needs the logged-in Mac session. Use the worker log
for failures before it starts processing the execution.

## Configure a fallback model

Each scheduled brief requires one primary provider in its feed configuration.
The worker checks for explicit authorization before starting the run. For
example, the daily configuration at `.cadence/autonomous-trial/feeds.json`
can authorize Luna with this entry.

```json
{
  "providers": [{"kind": "codex", "model": "gpt-6-luna", "authorized": true}]
}
```

To enable a fallback, add a top-level `fallback_provider` object to the same
configuration. For example, use an installed and approved local Ollama model.

```json
{
  "kind": "ollama",
  "model": "cadence-summarizer:16k",
  "authorized": true,
  "num_ctx": 16384,
  "num_predict": 4096,
  "structured_output": "prompt"
}
```

Use the [local Ollama setup](ollama.md), including disabled cloud features
on the Ollama server at port 11434.
Set `workflow.corrective_retries` to `1` to allow one correction of
invalid model output. The local `cadence-summarizer:16k` trial used this
setting to produce a validated five-story brief.
With a fallback configured, a generation transport failure can start one fresh generation
attempt using the same article snapshot. The attempts share the workflow's
call budget. The primary gets up to four minutes. A fallback over Ollama
gets the rest of a 25-minute generation budget and up to 20 minutes per
request once n8n has the extended wait. Other fallbacks keep the
eight-minute total budget.
Invalid output and failed configuration or permission checks stop the step.
Inspect the `.models.json` file alongside the draft for the model attempts.

For an existing installation, refresh the workflows between runs to
publish the 30-minute generation wait. Ingest and publication keep their
10-minute waits. The refresh replaces editor changes and briefly restarts
the dedicated n8n container. Export any dashboard edits first.

```sh
.venv/bin/python -m cadence.n8n.daemon refresh-workflows
```

Until the refresh succeeds, the worker keeps the eight-minute fallback
budget to fit the existing n8n wait.

## Automatic retries and partial success

n8n can queue two automatic retries for an action with a saved transient
result. The worker retries temporary feed reads using the same cutoff.
It preserves the original run and records each attempt in the queue.
Generation keeps its own corrective retry and fallback rules.

For publication, an explicit rate-limit rejection can be retried using
the same verified draft and create-only Storage key. The worker checks
Storage again before another upload. If acceptance remains uncertain,
the worker stops and alerts for review. A saved draft with terminal or
unconfirmed publication appears as **Partial Success**. Successful
automatic recovery stays quiet.

`inspect_run` shows the initial, automatic, and manual delivery attempts
and their recorded failures. Manual recovery uses the original run and
preserves those entries after a successful publication.

To roll out the publication changes, apply
[migration 004](../migrations/004_publication_attempts.sql) as the database
owner, then [refresh both n8n workflows](#configure-a-fallback-model)
between runs. Earlier delivery attempts show origin `unknown`. Until
migration 004 is applied, the worker keeps its previous publication
behavior.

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

This command starts a fresh n8n execution for an unclaimed request.
Automatic retries use the existing n8n execution after an action records
a transient result.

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
