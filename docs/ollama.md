# Ollama for a local Technology Brief

With the [project environment](../README.md) active, run
`python3 -m unittest tests.test_ollama` to exercise the CLI against
an offline HTTP stub. No model installation or credentials are required.

## Preparing a separately approved trial

Use a trusted local Ollama server with the selected GGUF or Safetensors
model already installed. This prototype targets the Ollama 0.20 API and compatible
servers. The adapter requires the server to report that cloud features
are disabled. One way to run a dedicated session when the default port
is free is `OLLAMA_NO_CLOUD=1 ollama serve`. This setting belongs to
the [server process](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features).
Cadence never changes server settings, starts a daemon or pulls a model.

In the local input file, replace a fake provider with this example.
Set `model` to the approved installed tag and `authorized` to `true`
only after reviewing the input and granting permission.

```json
{
  "kind": "ollama",
  "model": "example:4b",
  "authorized": false,
  "num_ctx": 8192
}
```

Cadence connects directly to `http://127.0.0.1:11434`. It ignores
environment proxies and follows no redirects. Before sending any
articles, it checks [server status and model details](https://github.com/ollama/ollama/blob/v0.20.0/server/routes.go)
via `/api/status` and `/api/show`. Unavailable models, remote aliases
and missing metadata stop the attempt. These checks assume a trusted
Ollama process owns the local port.

## Context and protocol

Each step uses one non-streaming [native generation request](https://docs.ollama.com/api/generate)
with its complete JSON prompt. The default `format` field supplies the
generated JSON Schema. Set `"structured_output": "prompt"` on the provider
to send the schema in the prompt and omit `format`. Both modes pass the
complete response text to the same validator. Invalid output can trigger
a corrective retry of the failed step. A failed transport, ambiguous
server response or incomplete generation stops processing.

Cadence sends `think: false` for structured steps. With Qwen 3.5 4B and
Ollama 0.33.2, the original native-schema batch stopped with an empty
final response and all generated text in the thinking field. Cadence
continues to validate only the final response.

Ollama's [Responses compatibility documentation](https://docs.ollama.com/api/openai-compatibility)
describes stateless `/v1/responses` and truncation control. It lacks the
per-request context size setting used here. Open Responses interoperability
remains unverified.

The adapter requests 8,192 tokens by default. Allow room for both the
input and generated brief when choosing
[`num_ctx`](https://docs.ollama.com/faq#how-can-i-specify-the-context-window-size).
Larger contexts can increase memory pressure. The adapter disables
[prompt truncation and context shifting](https://github.com/ollama/ollama/blob/v0.20.0/api/types.go).
Cadence checks the setting against the model's advertised limit.
It relies on the server to enforce the actual token limit. Confirm
support for both flags before any live trial. An oversized request or
an incomplete generation fails the comparison.

Use `num_predict` to override an installed model's output token limit.
Cadence accepts up to half of `num_ctx` for this override. A longer timeout
gives generation more time, while a larger output budget helps models
that stop at their token limit before completing the JSON response.
Keep the complete pool for a repeat. Inspect the reported token counts,
time and memory pressure separately during the live trial.
