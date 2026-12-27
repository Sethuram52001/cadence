# Apple Notes delivery trial

This prototype publishes a saved daily Markdown brief to private Supabase
Storage. It creates a separate publication run in the existing PostgreSQL
history. It leaves the original Temporal run and local file alone. A
`published` status means the uploader read back identical bytes. Verify
note creation separately on one iPhone.

## Set up a dedicated trial project

1. Follow the [PostgreSQL setup](temporal-integration.md#setup) through
   migration 001 and worker grants. Apply [migration 002](../migrations/002_publication_failures.sql)
   and grant the worker INSERT on cadence.publication_failures. No Temporal
   server is needed here.
2. In the same Supabase project create a **private** bucket named
   `cadence-briefs` allowing `text/markdown`. Create separate Auth users
   for the publisher and phone. Keep the cadence schema unexposed.
3. Substitute those user UUIDs in a private copy of
   [the access script](notes-access.sql) and run it once in SQL Editor.
   It revokes client access to Cadence history and requires a fresh
   Storage policy set. It requires the Supabase [operation helpers](https://supabase.com/docs/guides/storage/schema/helper-functions).
   If the draft policies were previously installed, review and replace
   them in one transaction before testing. Leaving the old permissive
   read policy active defeats the new restrictions. Keep the bucket private.
   Both identities need authenticated downloads and the
   [metadata operation](https://supabase.com/docs/guides/storage/security/permissions)
   `object.get_authenticated_info` because the gateway can check file
   metadata before returning the body. Only the reader can list files.
   Audit future policy additions because permissive policies combine.
4. Use the project publishable key and a signed-in publisher's short-lived
   access token. For a password trial, POST JSON with email and password
   to `https://PROJECT.supabase.co/auth/v1/token?grant_type=password`
   with the `apikey` header in a trusted local client. Take `access_token`
   from the response. Never put passwords, tokens or database URLs in
   shell history, logs, Git or chat. Never give the phone the publisher
   session, a database credential or an admin key.

Set these environment variables privately for the CLI process.

| Variable | Value |
| --- | --- |
| CADENCE_DATABASE_URL | Shared PostgreSQL worker DSN |
| CADENCE_SUPABASE_PROJECT | Project reference only |
| CADENCE_SUPABASE_PUBLISHABLE_KEY | Project key beginning with sb_publishable_ |
| CADENCE_PUBLISHER_ACCESS_TOKEN | Publisher Auth access token |

## Publish once per UTC date

Inspect the file first. Everything in it goes to the feed. Use an elapsed
or current UTC date and a saved UTF-8 brief beginning with `# Technology Brief`.

```sh
uv sync --locked --extra temporal-prototype
.venv/bin/python -m cadence.notes .cadence/temporal-integration/luna.md --date 2026-12-20
```

Repeat the same command to check the recorded result. History stores the
project, date, object reference and digest. A completed retry returns the
record without contacting Storage. After an interruption, retry with the
same bytes and date. A matching object completes the run. A [NoSuchKey response](https://supabase.com/docs/guides/storage/debugging/error-codes)
can hide denied reads. The default retry stops there. Check the exact
bucket and path independently in the Storage dashboard. Only if the
file is genuinely absent and permissions are correct, repeat the same
command with `--confirmed-absent`. It still requires NoSuchKey on retry
and never overwrites. Different bytes or other errors stop recovery.
The prototype has one feed and one immutable object per date.
Failed uploads and readback failures retain the attempt number, time
and error class in cadence.publication_failures even after recovery.
A failed history write stops the command and may leave a gap. A later
lookup can reconcile publication without repeating a successful upload.

## Test authentication first

Follow the [iPhone sign-in and renewal test](iphone-auth.md). Once renewal
works, disable the test automations. Leave the reader signed in. The
pickup script shares its Keychain entry and refreshes the session itself.
Avoid concurrent runs of either script.

## Build the iPhone Shortcut

1. In Notes, create a regular folder named **Cadence** under iCloud.
   In Finder, copy [Cadence Notes.js](../tools/iphone/Cadence%20Notes.js)
   into iCloud Drive → Scriptable. Check that **Cadence Notes** appears
   on your iPhone. Run it through Shortcuts only.
2. In Shortcuts create **Cadence Daily Brief**. Add **Find Notes** with
   **Folder is Cadence** and Limit off. Use a dedicated folder because
   the script receives the names of notes found there.
3. Add **Get Name** for the found notes (or select the Notes variable’s
   Name property). **Combine Text** with New Lines. Add a **Text** action
   with the literal word `Cadence` on line one and the Combined Text
   variable on line two. This produces a valid input even for an empty folder.
4. Add Scriptable’s **Run Script**. Select **Cadence Notes** and set its
   Parameter to the Text variable from step 3. Leave Run in App off.
   The script lists the feed in pages, skips existing titles, and
   returns a dictionary of missing Markdown briefs in ascending date order.
   Credentials stay inside Scriptable. Titles are compared locally.
5. Use **Get Dictionary Value** for key `briefs` from the script result.
   Add **Repeat with Each** on that value. Inside the loop, on
   [iOS 27](https://support.apple.com/en-mide/149045), pass Repeat Item
   as Markdown to **Create Note** in Cadence. On older versions try
   **Make Rich Text from Markdown** first. Turn **Show Compose Sheet**
   off. No notification action is required.
6. Run manually while unlocked and grant access. Verify the first line
   becomes the exact note name `Technology Brief YYYY-MM-DD` and the
   five links open. Run again. Expect zero additional notes.
7. After manual checks pass, schedule this shortcut using **Time of Day**
   and **Run Immediately**. Allow locked execution. Keep one device
   and one automation. Renamed or deleted notes can reappear. Overlap
   or delayed Notes indexing can produce duplicates. If a run stops
   halfway through, wait for Notes to index before trying again.

## Acceptance checks on the device

- With the reader identity, verify list and download work. In the trial
  project verify a disposable insert is denied, updates and deletes have
  no effect, other prefixes are invisible and history is inaccessible.
  Verify single and batch signed URL creation fail for both identities.
  Confirm the publisher can create and read back but cannot list.
  Check object contents with the publisher after each denial.
- Turn the Mac off, leave the iPhone online and locked and let the
  automation fire. Verify one note, its exact title and all five links.
  Run again and confirm the count stays one.
- Pause pickup, publish three other due dates, then repeat the locked
  test. Expect three additional notes in date order and none on replay.
  Repeat after three days offline to test real session renewal.
- Record any unlock prompts, expired sessions, partial pages or duplicates.
  The live trial remains open until these pass.

See Supabase's [Storage policies](https://supabase.com/docs/guides/storage/security/access-control),
[listing](https://supabase.com/docs/reference/javascript/storage-from-list)
and [session rotation](https://supabase.com/docs/guides/auth/sessions)
and Apple's [automation guide](https://support.apple.com/guide/shortcuts/add-automations-apdfbdbd7123/ios).
