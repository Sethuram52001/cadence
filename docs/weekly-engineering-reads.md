# Weekly Engineering Reads

The Mac worker admits an occurrence at 08:00 Asia/Kolkata on Saturday. On wake
it can start the same occurrence later that Saturday. The scheduled time is
the cutoff even when generation starts later. The daily brief goes first
when both are due, so they can use the same worker lock.

The selection window starts seven days before the cutoff and ends just
before it. Choose up to five pieces with transferable engineering ideas and
enough evidence to explain a concrete implementation, result or trade-off.
Each pick has a link, publisher and 100–150 words of reading guidance.
Cadence counts the overview and depth together and checks each final pick.
The starter configuration allows one corrective retry for an invalid response.
A quiet week can have fewer picks or a note indicating that none qualified.

Edit the [starter feed list](../examples/weekly-feeds.json), or override it in
`.cadence/n8n-supabase/weekly-feeds.json` with the same workflow ID. The
starter list covers [Cloudflare Engineering](https://blog.cloudflare.com/tag/engineering/),
[The GitHub Blog](https://blog.github.com/),
[Kubernetes](https://kubernetes.io/blog/), [Go](https://go.dev/blog/),
[Charity Majors](https://charity.wtf/) and
[Simon Willison](https://simonwillison.net/about/).
Use feeds that provide publication timestamps and enough article text to
evaluate the engineering details. Ingest failures follow the existing retry
and alert behavior.

## Local review

Build workflow JSON with `npm --prefix n8n run build -- "$PWD/build/weekly" --weekly`.
The weekly parent is `cadenceWeeklyMain`. Both parents call
`cadenceLiveStep` for ingest, generate and publish. The weekly request ID is
`weekly-YYYY-MM-DD`, with its own execution history and Storage object
under `weekly/YYYY-MM-DD.md`.

To exercise real feeds locally without uploading a brief, run collection
and generation as separate commands. The example cutoff represents one
Saturday occurrence. Pick a recent cutoff while the feeds still contain the
week's posts.

```sh
mkdir -p build/weekly-preview
python -m cadence.ingest examples/weekly-feeds.json \
  --cutoff 2027-01-02T08:00:00+05:30 --output build/weekly-preview/articles.json
python -m cadence build/weekly-preview/articles.json --output build/weekly-preview/draft
```

Generation uses the configured provider and sends the exported articles to
that provider. The Markdown stays in the preview directory.

## Activation after approval

From the checkout used by the installed Mac worker, apply
[the weekly Storage policies](weekly-notes-access.sql) using the existing
publisher and reader Auth identities. Publish the workflow definitions
with `python -m cadence.n8n.daemon refresh-workflows --include-weekly`.
Reload the LaunchAgent from the updated checkout so it picks up the new
schedule. Update the Scriptable copy of [Cadence Notes](../tools/iphone/Cadence%20Notes.js).
The same iPhone shortcut will then pick up both editions with distinct dated titles.
Keep the existing automation and allow time for Saturday generation before pickup.

If a listing or download fails, the Shortcut still receives all valid
briefs under the existing `briefs` key. Scriptable logs the failed stages
and includes them in the optional `warnings` list. If an error leaves no
briefs to deliver, the Shortcut reports the failure. The next pickup checks
missing titles again, so allow Notes to index successful additions first.

Use `python -m cadence.n8n.retry_unclaimed --edition weekly` for an eligible
expired ingest on the same Saturday. The existing publication recovery
command takes the original occurrence ID and reads or uploads only that
edition's saved draft.
