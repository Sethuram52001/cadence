# Run a daily Technology Brief

The job checks one scheduled date, runs at most once and exits. An external
scheduler must start it. No cloud resources or recurring triggers are
installed by this command.

## Offline check

Run `python3 -m unittest tests.test_schedule tests.test_remote tests.test_ingest` from the
project environment. Tests use controlled clocks, a fake provider and
in-memory history and storage. They require no credentials.

## One live invocation

Use a dedicated trial feed for one workflow. All publishers for the feed
share the same dated object names. Complete the [database and private
storage setup](apple-notes.md#set-up-a-dedicated-trial-project), including
both migrations. For a host run install the PostgreSQL dependency with
`uv sync --locked --extra remote`.

Supply these privately to the job process.

- `CADENCE_DATABASE_URL` for the worker
- `CADENCE_SUPABASE_PROJECT` and `CADENCE_SUPABASE_PUBLISHABLE_KEY`
- `CADENCE_PUBLISHER_ACCESS_TOKEN` for a valid publisher session

For automatic [feed collection](article-export.md#collect-publisher-feeds),
append `--feeds .cadence/daily/feeds.json` to the command below. Set the workflow ID
to match the job and configure one authorized provider. After claiming
the run, the job collects once using the scheduled instant as the cutoff.
The export stays in memory. A failed source stops generation and publication.
The job never falls back to an old export. Test with the collection-only
command before claiming a real occurrence.

For manual input, omit `--feeds`. Put a trusted [article export](article-export.md) in the private workspace
as `YYYY-MM-DD.json` using the scheduled date in the chosen zone. Set
the workflow ID to match the command and configure one authorized provider.
The cutoff must equal the scheduled instant. For example, 08:00 in
Asia/Kolkata on 2026-12-23 corresponds to 2026-12-23T02:30:00Z.
The workspace needs write access and hard link support for saved artifacts.

The following example can send data to the configured provider and publish
a real brief. Use it only after reviewing the export and provider permissions.

```sh
python3 -m cadence.remote daily-tech-brief .cadence/daily --at 08:00 --zone Asia/Kolkata
```

The command selects today in the schedule zone. For a delayed trigger
after midnight, append e.g. `--day 2026-12-23`. A repeated wall time uses
the first occurrence. A spring clock gap shifts the time forward by the
gap. A skipped calendar date has no occurrence.

- Before the due time the job reports `not_due`.
- A successful claim records the scheduled and actual start times, saves
  Markdown under `artifacts/` and verifies the private upload by reading it back.
- A duplicate reports the existing status. Only a published duplicate
  exits successfully. Check history and storage before intervening in
  an unfinished run. Repeating the command cannot regenerate or redeliver it.
- A database outage stops execution. A failed or stale export after claim
  records `generation_failed`. Keep the workspace for manual recovery.

## Before unattended operation

Verify feed coverage or provide fresh exports. Supply remote model access, a renewable publisher session
and persistent artifact storage. A temporary job filesystem loses saved
files on exit. Configure the scheduler and spending limits separately.
Automatic discovery of missed dates, recovery of interrupted jobs, the
Mac daemon and iPhone pickup remain separate work.
