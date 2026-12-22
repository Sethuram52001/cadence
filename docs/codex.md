# Codex CLI trial

Codex is an external recipient. Obtain separate approval for the articles,
editorial settings, model, account and expected usage. Keep the provider
off until those details and isolation have been reviewed.

```json
{"kind": "codex", "model": "replace-with-reviewed-model", "authorized": false}
```

For the daily Technology Brief, use `gpt-6-luna` as the configured model.
See the [provider decision](adr/0003-model-selection.md#provider-comparison).

## Compatibility and isolation

With the [project environment](../README.md) active, run
`python3 -m unittest tests.test_codex` to exercise the process boundary
offline. Tests use a temporary executable and invented credentials.

Use a trusted Codex executable on `PATH`. Before live use, check the
installed CLI against the [adapter](../cadence/codex.py) and current
[configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference).
For example, these commands inspect controls without a prompt.

```sh
codex --version
codex exec --help
codex --no-daemon --disable shell_tool features list
```

In CLI 0.177.4, `shell_tool` controls command execution. The
`unified_exec` flag controls resumable commands and ignores user opt-outs.
It can stay enabled when `shell_tool` is disabled. Cadence checks for
disabled command tools, hooks, apps, browser access and the other tool
capabilities listed in the adapter. It accepts reviewed supporting flags
and rejects unknown enabled flags. A CLI upgrade may require review.

Use a dedicated file-backed ChatGPT login. Set `CADENCE_CODEX_HOME` to
the private directory containing its `auth.json` outside the repository.
Cadence links that file into a temporary home, checks `codex login status`
and requires `codex mcp list --json` to return an empty server list.
The child environment contains only the temporary home paths and `PATH`.

The feature and MCP checks passed with a clean, unauthenticated home on
0.177.4. They cannot establish all capabilities of an authenticated
session. Review managed settings and workspace context before authorizing
any data. A read-only sandbox still permits reads. A tool event detected
after submission cannot undo its effects.

## Input and output

Each call uses [non-interactive Codex](https://learn.chatgpt.com/docs/non-interactive-mode)
in a new, empty working directory with a read-only sandbox, no approval
prompts, no daemon, ephemeral execution and disabled search. The complete
request for the current step arrives through stdin. Use a request budget
that leaves enough context for generation and any corrective feedback.

Cadence checks `codex exec --help` before planning the batches. It uses
`--output-schema` when available and includes the schema in the prompt
otherwise. Set `structured_output` to `native` to require the flag or
`prompt` to always include the schema in the prompt. Both paths use `--output-last-message` for the final
text in a private temporary file. The CLI event stream from `--json`
supplies completion status and available usage. A failed turn, unexpected
tool event or missing file stops processing. The shared validator checks
the complete final text and applies the workflow's corrective retry policy.
Codex CLI 0.177.4 emits three reviewed warnings before the turn about
deprecated search flags and disabled Code Mode. Cadence accepts those
exact startup messages. Other error events stop the attempt.
