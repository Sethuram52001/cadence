# 0003 — Keep AI provider choices outside workflow logic

Accepted for the interface and selection rules. GPT-6 Luna is the initial
model choice for the daily Technology Brief.

## Context

A brief may need lightweight classification and more demanding synthesis.
Changing models or moving a workflow between machines should require only
authorized configuration changes when the new environment supports the task.

## Decision

Keep model names, provider SDKs, credentials and transport details out
of workflow logic. Adapters translate requests and results. Prefer open
specifications where the providers support them. Keep publication under
the runner's control.

Each AI step inherits a workflow default or uses an explicit override.
After safe retries a step can use one explicitly configured fallback.
Fallback is disabled by default. Check permissions for the recipient and
inputs before each attempt. Switching from a local model to a cloud model
requires prior authorization. Record which model executed each attempt.

The Technology Brief implements this at the generation step. Its
configured fallback starts from the frozen article snapshot if the
primary generation transport is unavailable. See the
[operator guide](../unattended.md#configure-a-fallback-model).

## Alternatives and tradeoffs

Using a single SDK throughout would simplify early development but tie
workflows to that SDK. Adapters require tests for capabilities that differ
across providers. Reject incompatible settings before sending any content.

## Provider comparison

Use GPT-6 Luna through the Codex CLI for the daily Technology Brief for
now. In the first live comparison on the same 17 public posts, Luna
produced the more accurate brief and completed its successful run
faster than the local Qwen 3.5 4B. Select it in the daily workflow's
provider configuration. The offline example continues to use fake
providers. Remote scheduling and other workflows have separate
provider decisions.

The [MVP baseline](../specs/product-requirements.md#data-sharing-and-ai)
remains one external provider for manual and locally scheduled briefs. Keep comparing
local alternatives on the same approved public articles as needed.
Evaluate Open Responses for compatible HTTP endpoints.

Switch adapters by configuration alone. Verify source references, factual
accuracy and output structure. Measure latency, memory pressure and usage.
Test a denied fallback with fake providers and confirm that no data leaves
the Mac. Verify a remote model path if remote scheduling resumes. A locally invoked CLI can still send inputs externally.
