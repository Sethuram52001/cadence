"""OpenAI-compatible Chat Completions with an operator-pinned endpoint and model."""

import http.client
import json
import os
from urllib.parse import urlsplit

from .guardrails import ProviderUnavailable, decode_document


def generate(provider, request, audit):
    model = provider["model"]
    if model != os.getenv("CADENCE_CHAT_MODEL"):
        raise ValueError("Set CADENCE_CHAT_MODEL to the authorized model")
    endpoint = urlsplit(os.getenv("CADENCE_CHAT_ENDPOINT", ""))
    if (endpoint.scheme != "https" or not endpoint.hostname or endpoint.username is not None
            or endpoint.query or endpoint.fragment or not endpoint.path.endswith("/chat/completions")):
        raise ValueError("Set CADENCE_CHAT_ENDPOINT to an HTTPS Chat Completions URL")
    headers = {"Content-Type": "application/json"}
    key = os.getenv("CADENCE_CHAT_API_KEY")
    if key and not all(33 <= ord(char) <= 126 for char in key):
        raise ValueError("Invalid Chat Completions credential")
    if key:
        headers["Authorization"] = "Bearer " + key
    payload = {"model": model, "stream": False, "messages": [
        {"role": "user", "content": audit.check(json.dumps(request, ensure_ascii=False))}]}
    if provider.get("structured_output", "native") == "native":
        payload["response_format"] = {"type": "json_schema", "json_schema": {
            "name": "cadence", "strict": True, "schema": audit.schema}}
    connection = http.client.HTTPSConnection(endpoint.hostname, endpoint.port, timeout=audit.timeout(180))
    try:
        connection.request("POST", endpoint.path, json.dumps(payload).encode(), headers)
        response = connection.getresponse()
        if response.status != 200:
            if response.status == 429 or 500 <= response.status < 600:
                raise ProviderUnavailable(f"Chat Completions HTTP {response.status}")
            raise ValueError(f"Chat Completions HTTP {response.status}")
        limit = 2_097_152
        raw = response.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("Chat Completions response too large")
        result = decode_document(raw)
    except TimeoutError:
        raise
    except (http.client.HTTPException, OSError):
        raise ProviderUnavailable("Chat Completions transport failed") from None
    except UnicodeError:
        raise ValueError("Invalid Chat Completions encoding") from None
    finally:
        connection.close()
    if not isinstance(result, dict) or "error" in result:
        raise ValueError("Invalid Chat Completions response")
    usage = result.get("usage")
    if isinstance(usage, dict):
        audit.usage(usage.get("prompt_tokens"), usage.get("completion_tokens"))
    audit.confirm_model(result.get("model"))
    match result.get("choices"):
        case [{"finish_reason": "stop", "message": {"role": "assistant",
                                                    "content": str(text)} as msg}] if (
                not msg.get("refusal") and not msg.get("tool_calls") and not msg.get("function_call")):
            return text
        case _:
            raise ValueError("Expected one complete Chat Completions answer")
