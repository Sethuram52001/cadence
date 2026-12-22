# AI guardrails for the Technology Brief

Start with the [offline example](../examples/brief.json). A successful
run produces a brief per provider and a local `review.json`. A failed
comparison exits nonzero. If one provider succeeds, you can still review
its brief. Use a fresh directory to keep earlier results separate.

## Settings

| Setting | Default | Effect |
| --- | --- | --- |
| `workflow.corrective_retries` | 1 | Additional attempts per failed step. Set to 0 to disable corrections. |
| `workflow.max_model_calls` | Unset | Optional shared ceiling across both providers, including summaries, merges, selection and retries. Zero prevents generation. |
| `providers[].max_input_bytes` | 131072 | Maximum UTF-8 bytes in a serialized prompt, including any inline schema and feedback. |
| `providers[].structured_output` | Prefer native | Set `native` to require provider schema support or `prompt` to include JSON Schema in the prompt. |
| `providers[].num_ctx` | 8192 | Ollama only. Requested context in tokens. |

The [Codex adapter](codex.md) checks CLI support before sizing requests.
The [Ollama adapter](ollama.md) assumes native schema support unless
configured for prompt mode. A failed call never changes the recipient
or output mode. A call ceiling cannot enforce a monetary limit.

Cadence checks required input, permissions, static provider settings and
the minimum planned calls for both providers before generating anything.
It rechecks permission, remaining calls and prompt size at every attempt.
Extra consolidation and corrections can exhaust the budget during a run.

## What happens to a long article?

If the entire input fits, the model selects directly. Otherwise Cadence
asks for notes on every candidate in batches. It splits an oversized
article at paragraph, line, word or character boundaries, preserving
whitespace, order and ID. It validates each reply, merges the notes per
article and gives the model all candidates for final selection. If notes
still exceed the limit, Cadence asks for shorter notes. It stops if the
metadata cannot fit or consolidation cannot reduce the input sufficiently.

The planner reserves 256 bytes for corrections when enabled. For Ollama
it additionally limits prompt bytes to half the configured token window.
This conservative estimate leaves room for the template and generation.
Actual token use varies with the model. Choose limits with room for
provider overhead, native schema and output. A provider context failure
stops the attempt. Verify comprehension against the original sources.

## What qualifies for correction?

[Strict Pydantic models](../cadence/brief.py) define the AI input and
output. Cadence generates JSON Schema from the response model. Both
output modes use the [same validator](../cadence/guardrails.py).

- After transport decoding, the entire answer must be one JSON document.
  Prose, code fences, duplicate keys, nonfinite numbers and additional
  documents fail validation. Cadence never extracts or repairs JSON.
- The response must contain only `stories`. Each story needs exactly
  `id`, `overview` and `depth`, all visible strings. Each step checks the
  requested count, distinct IDs from that input and plain text. Cadence
  renders the original URLs from the snapshot.
- A parsing, schema or workflow rule failure spends the same step's
  correction allowance. Cadence resends the original input and instructions
  with an error code, field, expected constraint and request for a complete
  replacement. It omits the rejected reply. Successful steps stay in memory.
- A timeout, denied permission, exhausted budget, invalid required input
  or broken provider protocol stops that attempt without correction.

Inspect `attempts[].calls` in the report for step names, attempt numbers,
validation errors and submitted body hashes. Totals include corrections.
A token total is available only when every call reported that count.
Validation checks structure and workflow rules. Factual accuracy, reading
time and dedicated prompt injection defenses remain outside these checks.
