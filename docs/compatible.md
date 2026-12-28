# OpenAI-compatible Chat Completions

Use an endpoint authorized to receive the full article text. Set the exact HTTPS
URL and model in the worker environment. Keep the optional bearer token in
`CADENCE_CHAT_API_KEY`, supplied by a secret manager. If unset the request is
anonymous. Clear any unrelated token before changing endpoints.

```sh
export CADENCE_CHAT_ENDPOINT=https://example.org/v1/chat/completions
export CADENCE_CHAT_MODEL=example-model
```

Replace the provider list in a private feed configuration or article export.

```json
{
  "providers": [
    {"kind": "compatible", "model": "example-model", "authorized": true}
  ]
}
```

The provider sends a single user message per call. Native mode requests strict
JSON Schema. Set `"structured_output": "prompt"` for servers without native
schema support. Both modes use Cadence's strict validation and call budget.
The response must identify the exact requested model and contain one complete
assistant answer. Redirects, rate limits, refusals and tool calls stop the
attempt. No alternate model is selected. Model pinning cannot enforce pricing.
Check account limits before authorizing any live run.

Use a fresh output directory for each independent run. Compare the cutoff,
article hashes, selected links, elapsed times and validation errors in
`review.json`. Five candidates for five slots only test synthesis and ordering.
