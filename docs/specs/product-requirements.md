# Cadence product requirements

These requirements apply across recurring responsibilities and one-off
requests. See the [product vision](../product/vision.md) for the goals and
the [glossary](../../CONTEXT.md) for shared terms.

## Release scope

The MVP supports one workflow template, **Technology Brief**. Each brief
opens with a concise overview, followed by deeper explanations and links
to the original articles. Users define workflows, shared settings,
overrides, schedules and permissions in code. Personal settings and
credentials stay out of shared source.

The macOS CLI supports manual execution and a single history view for
local and remote runs. Scheduled work can run on the Mac with automatic
catch-up or remotely while the Mac is off. Workflows run directly with
their configured permissions. Keep the core portable.

Delivery has two milestones, both required for the MVP.

1. Display results in the terminal and save them to local files.
2. Retain both options and publish each brief for retrieval by Shortcuts
   on an iPhone. The intended reading destination is Apple Notes.

Later, users should be able to manage work remotely, including submitting
requests, monitoring progress, receiving results and approving actions.
An optional preview should show planned actions, data sharing and
destinations without contacting external services or making changes.

## Workflow identity and settings

Each workflow has its own settings, permissions, schedules and run history.
For example, Morning Brief and Engineering Digest can both use the
Technology Brief template. Changing the delivery destination or granting
an external model access for Morning Brief leaves Engineering Digest
unchanged.

A template defines what the workflow does and which inputs it accepts.
For example, the Technology Brief template accepts an article count.
Workflows inherit values from the user's shared settings for that activity.
They do not inherit from one another. Each workflow can override individual
values while continuing to inherit the rest. Changes to shared settings
cannot expand a workflow's permissions.

| Change | Morning Brief | Weekend Digest |
| --- | --- | --- |
| Shared count is 5 | Inherits 5 | Overrides with 15 |
| User changes the shared count to 10 | Inherits 10 | Keeps 15 |
| User removes the Weekend Digest override | Inherits 10 | Inherits 10 |

## Scheduled work

The local daemon handles manual and locally scheduled runs. For a manual
request, the CLI tries once to start an enabled but stopped daemon, waits
briefly for readiness and submits the request once. If startup fails,
explain how to recover. Leave an explicitly disabled daemon stopped.
Closing the terminal after acceptance leaves the run active.

Both runners require database access. If the Mac is off at 8 AM and
wakes at noon with access to Supabase, a local brief
due at 8 AM starts automatically at noon. A remote brief due at 8 AM
runs and publishes independently of the Mac. Opening the Mac at noon
must not repeat the remote occurrence.

History records the scheduled time and actual start time separately for
scheduled runs. Execution duration excludes any delay before work starts.
For example, a workflow scheduled for 8 AM that starts at noon and finishes
at 12:01 PM has a four-hour start delay and a one-minute execution duration.

Each scheduled occurrence has at most one run. **Run early** is available
only for local schedules in the MVP. It links a manual run to the selected
occurrence when execution starts, even if the run later fails. **Run now**
is independent and leaves both local and remote schedules intact.

For an 8 AM local schedule, these actions have different effects.

| User action at 7:55 AM | If delivery is awaiting a retry at 8 AM |
| --- | --- |
| Run now | The 8 AM occurrence starts its own run. The independent run keeps its own retry history. |
| Run today's 8 AM occurrence early | The retry belongs to the existing run. Cadence starts no second run at 8 AM. |

When the database is available, history retains a missed scheduled occurrence
with its scheduled time and the reason when known. For example, a reminder
that expires before the computer becomes available appears as skipped
because it expired. It contributes no runs, attempts or execution failures.

## Data sharing and AI

The MVP baseline is one external AI provider for all three execution
modes. The [provider comparison](../adr/0003-model-selection.md) will
inform any change to that scope. A remote brief must be able to use its
configured model while the Mac is off.

AI steps inherit the workflow's default model. A step can override its
model and optionally name one fallback. Removing an override restores
inheritance. Fallback is off by default. After safe retries, use the
configured fallback only if available and authorized for those inputs.
Otherwise stop the step and report the failure. The workflow default
never acts as an implicit fallback. Record the model used for each attempt.

Users grant, change or revoke permission to share sensitive inputs when
defining or editing a workflow. Runs follow those settings without
prompting for consent. Cadence must withhold any data the user has not
authorized it to share with the recipient.

Permission to publish a brief is separate from permission to send inputs
to the AI provider. Without the latter, Cadence must withhold the inputs.

## Artifacts and deliveries

Cadence tracks each delivery of an artifact separately. Formatting the
same content for different destinations preserves the artifact's identity.

For Apple Notes, Cadence completes delivery when it successfully publishes
the brief for pickup. History reports publication. Shortcuts retrieves
the artifact and creates the note independently. If the phone is offline
for three days, all three briefs remain available for pickup. Cadence
does not track note creation, synchronization or reading.

Saving a brief to a file and publishing it produces one artifact and two
deliveries. If the file is saved and publication fails, a safe retry
reuses the brief and retries only publication. The saved file stays untouched.

While an automatic publication retry is pending, the delivery failure alone
does not trigger an alert. If the retries end with the file saved and
the brief unpublished, mark the run as **Partial Success** and alert the
user about the publication failure. If a manual retry completes the remaining
delivery, mark the same run **Successful** and preserve the earlier
outcome and attempts in history.

## History, recovery and alerts

Supabase PostgreSQL holds one [authoritative history](../adr/0002-history-and-artifacts.md)
for local and remote runs. The CLI identifies where each run executed.
If the database is unreachable, fail the request before starting workflow
steps. A failed history query reports that history is unavailable.

If a required database operation fails mid-run, stop and surface the
failure to the caller or job runner. The outage can prevent recording
that failure in history. Preserve completed deliveries and treat any
unconfirmed effects as uncertain. The MVP has no local history store,
sync queue or archive. Reconnecting alone never retries failed work.

Run history is the only record Cadence maintains of past executions.
It records the workflow, execution time, duration, outcome, retries,
status of each delivery, failure reasons and references to saved artifacts.
Keep original inputs, generated content and intermediate data out of
history. Runs do not carry a separate snapshot of workflow state.

History identifies each retry as manual or automatic. If a user retries
delivery after a reported failure, Cadence reuses the existing result
and records the new attempt in the original run. A successful retry
updates the run's outcome while preserving the earlier failure. A rerun
starts a separate history entry.

| Situation | Expected behavior |
| --- | --- |
| An action already succeeded | Skip it when retrying the work. |
| An action's outcome is uncertain | Check the outcome where possible. Retry only if another attempt cannot duplicate the effect. |
| A duplicate remains possible and the outcome is unknown | Stop retrying that action, record the uncertainty and alert the user. |
| A retry succeeds without user intervention | Retain the retry history and deliver the result without an extra alert. |
| A run ultimately fails or needs intervention | Alert the user. These are the only cases that warrant a problem alert. |

## MVP acceptance

Functional completion requires passing the build, offline tests and CI,
plus a separate authorized end-to-end trial. A week of daily use is optional.

| Check | Expected result |
| --- | --- |
| Run the brief manually from the CLI | Terminal and file output reflect the same brief. An independent run leaves the schedule intact. |
| Request a run with the enabled daemon stopped, then close the terminal after acceptance | The CLI starts the daemon once. The accepted run finishes once. |
| Request a run with the daemon explicitly disabled | The daemon stays stopped and the CLI explains how to enable it. |
| Advance a controlled clock past a scheduled time with the Mac off | Local work catches up once. Remote work publishes once without waiting for the Mac. Both outcomes appear in CLI history. |
| Simulate an unreachable database before local or remote execution | The request fails before any model call or delivery. Restoring connectivity alone starts no work. |
| Simulate a database outage after a delivery succeeds | The runner reports the failure and stops. The successful delivery is never repeated. |
| Withhold permission in a test using a fake AI provider | The provider receives no input. |
| Make a local AI step unavailable with an external workflow default | Without an authorized fallback, no input leaves the machine. A permitted fallback records its attempt in the same run. |
| Simulate a failed publication and an uncertain handoff | Safe retries reuse the artifact. Unresolved uncertainty stops further attempts when duplication is possible. |
| Review a generated brief against its sources | The overview stands on its own, explanations reflect the articles and the links open the original sources. |
| Run the real integration trial with the Mac off and an online, locked iPhone | Verify remote publication and unattended note creation with working links and no duplicates. Verify this separately from the publication status shown by Cadence. |

Routine tests use isolated data and fake providers. They run offline
and never send real notifications. The iPhone delivery path still needs
validation during the real trial.
