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

The n8n schedule triggers ingest, generation through Luna and private Storage
publication. The Mac must be logged in with network and Keychain access.
After a missed trigger, startup or wake checks today's queue and can request
today's run. Earlier days are skipped. The feed window ends at 08:00 IST.
Cadence filters out story links from the last two daily briefs. If no eligible
stories remain, ingest fails and no note is published.

Check [n8n executions](http://127.0.0.1:15680) and the log for a successful parent
and exact Storage readback. Apple Notes pickup runs independently on the iPhone.
If the Mac wakes after pickup, run the Shortcut again after publication.

A local dated marker prevents automatic retries after a failure. Check the
queue, run history and Storage before attempting recovery. A failed credential
check or unavailable database can leave an n8n execution waiting.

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
