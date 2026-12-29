"""Native Ollama transport for the local Technology Brief experiment."""

import http.client
import json

from pydantic import PositiveInt, model_validator

from .guardrails import Provider, ProviderUnavailable, decode_document

ENDPOINT = "http://127.0.0.1:11434"


class OllamaProvider(Provider):
    num_ctx: PositiveInt = 8192
    num_predict: PositiveInt | None = None
    endpoint: str = ENDPOINT

    @model_validator(mode="after")
    def require_local(self):
        if self.endpoint != ENDPOINT:
            raise ValueError(f"Ollama requires the local endpoint {ENDPOINT}")
        if self.model.lower().strip().endswith((":cloud", "-cloud")):
            raise ValueError("Ollama requires a local model tag")
        if self.num_predict is not None and self.num_predict > self.num_ctx // 2:
            raise ValueError("Ollama output budget must fit within half of num_ctx")
        return self

    @property
    def prompt_limit(self):
        # Reserve half the configured context for the template and response.
        return min(self.max_input_bytes, self.num_ctx // 2)


def _request(path, payload=None, *, timeout):
    # A direct connection avoids proxy environment variables and redirects.
    connection = http.client.HTTPConnection("127.0.0.1", 11434, timeout=timeout)
    try:
        if payload is None:
            connection.request("GET", path)
        else:
            connection.request("POST", path, json.dumps(payload).encode(),
                               {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            if response.status >= 500:
                raise ProviderUnavailable(f"Local Ollama {path} failed with HTTP {response.status}")
            raise ValueError(f"Local Ollama {path} failed with HTTP {response.status}")
        data = decode_document(response.read().decode())
        if not isinstance(data, dict) or "error" in data:
            raise ValueError("Invalid local Ollama response")
        return data
    except TimeoutError:
        raise
    except (OSError, http.client.HTTPException):
        raise ProviderUnavailable(f"Local Ollama {path} request failed") from None
    except UnicodeError:
        raise ValueError("Invalid local Ollama encoding") from None
    finally:
        connection.close()


def _local_model(provider, audit):
    model = provider.get("model")
    cloud = _request("/api/status", timeout=audit.timeout(30)).get("cloud")
    if not isinstance(cloud, dict) or cloud.get("disabled") is not True:
        raise ValueError("Start local Ollama with OLLAMA_NO_CLOUD=1")
    metadata = _request("/api/show", {"model": model}, timeout=audit.timeout(30))
    details = metadata.get("details")
    if (metadata.get("remote_host") or metadata.get("remote_model")
            or not isinstance(details, dict)
            or details.get("format") not in ("gguf", "safetensors")):
        raise ValueError("Could not verify a local Ollama model in a supported format")
    info = metadata.get("model_info")
    if not isinstance(info, dict) or not info.get("general.architecture"):
        raise ValueError("Ollama did not report the model context metadata")
    limit = info.get(f"{info['general.architecture']}.context_length")
    context = provider.get("num_ctx", 8192)
    if type(limit) is not int or type(context) is not int or not 0 < context <= limit:
        raise ValueError("Cannot verify requested context against the Ollama model limit")
    return model, context


def generate(provider, request, audit):
    model, context = _local_model(provider, audit)
    payload = {
        "model": model,
        "prompt": audit.check(json.dumps(request, ensure_ascii=False)),
        "stream": False,
        "think": False,
        "truncate": False,
        "shift": False,
        "options": {"num_ctx": context},
    }
    if provider.get("structured_output", "native") == "native":
        payload["format"] = audit.schema
    if provider.get("num_predict") is not None:
        payload["options"]["num_predict"] = provider["num_predict"]
    result = _request("/api/generate", payload, timeout=audit.timeout(1200))
    audit.usage(result.get("prompt_eval_count"), result.get("eval_count"))
    audit.confirm_model(result.get("model"))
    if (result.get("remote_model") or result.get("remote_host")
            or result.get("done") is not True or result.get("done_reason") != "stop"
            or result.get("truncated")):
        raise ValueError("Incomplete or unexpected local Ollama generation")
    if not isinstance(result.get("response"), str):
        raise ValueError("Missing Ollama response text")
    return result["response"]
