# Cadence workflows

Edit [workflows.ts](workflows.ts) to change the graph shown in the editor.
Reimporting replaces dashboard edits. The [Compose definition](deploy/supabase.yaml)
runs one n8n container using Supabase. The [deployment code](../cadence/n8n/supabase.py)
manages imports and keeps credentials outside the generated definitions.

From the repository root with Node.js 24, build locally without deploying.

```sh
npm --prefix n8n ci
npm --prefix n8n test
npm --prefix n8n run build -- "$PWD/build/n8n" --scheduled
```

The output contains the parent in `main.json` and child in `step.json`.
Use `--scheduled` for the daily schedule and CLI, `--weekly` for the weekly
parent triggered by the Mac worker, `--live` for the daily CLI alone, or
`--sandbox` for the [isolated development stack](../docs/n8n-sandbox.md).

For an existing Supabase setup, use `python -m cadence.n8n.daemon status`
to check the [Mac worker](../docs/unattended.md). The manual command
`python -m cadence.n8n.supabase` starts a real brief and can publish to Storage.
