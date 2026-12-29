"""Provider-independent AI contracts and validation failures."""

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, NonNegativeInt, PositiveInt, ValidationError


class Contract(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Policy(Contract):
    corrective_retries: NonNegativeInt = 1
    max_model_calls: NonNegativeInt | None = None


class CallBudget:
    """A single optional ceiling across providers, stages and retries."""

    def __init__(self, policy: Policy):
        self.remaining = policy.max_model_calls

    def require(self, count):
        if self.remaining is not None and self.remaining < count:
            raise ValueError("Insufficient model call budget")

    def consume(self):
        self.require(1)
        if self.remaining is not None:
            self.remaining -= 1


class Provider(Contract):
    kind: str
    model: str
    authorized: bool
    structured_output: Literal["native", "prompt"] = "native"
    max_input_bytes: PositiveInt = 131072
    fallback: str | None = None

    @property
    def prompt_limit(self):
        return self.max_input_bytes


class RuleViolation(ValueError):
    """Only trusted rule descriptions may appear in a corrective request."""

    def __init__(self, code: str, field: str, expected: str):
        self.feedback = {"code": code, "field": field, "expected": expected}
        super().__init__(f"{field}: {expected}")


class ProviderUnavailable(ValueError):
    """A generation transport could not complete the request."""


def check_input(contract, payload, *, label="request"):
    try:
        return contract.model_validate(payload)
    except ValidationError as error:
        issue = _schema_issue(error, root=label)
        raise ValueError(f"Invalid input {issue}") from None


def _schema_issue(error, *, root="response"):
    first = error.errors(include_url=False, include_input=False, include_context=False)[0]
    path = first["loc"]
    if first["type"] == "extra_forbidden":
        # Unknown keys, just like values, can contain untrusted model output.
        path = path[:-1]
    return RuleViolation(first["type"], ".".join(map(str, path)) or root,
                         first["msg"])


def _unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return result


def decode_document(text):
    """Reject ambiguous data before a parser can discard keys or normalize it."""
    try:
        data = json.loads(text, object_pairs_hook=_unique_fields)
        # Reject unpaired Unicode surrogates, non-finite constants and float overflow.
        json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        return data
    except (ValueError, TypeError, RecursionError):
        raise ValueError("Expected one UTF-8 JSON document with unique keys and finite numbers") from None


def parse_response(contract, text):
    try:
        result = decode_document(text)
    except ValueError as error:
        raise RuleViolation("invalid_json", "response", str(error)) from None
    try:
        return contract.model_validate(result)
    except ValidationError as error:
        raise _schema_issue(error) from None


def size(value):
    return len(json.dumps(value, ensure_ascii=False).encode())


def run_step(message, *, output, validate, send, retries, calls, provider, budget):
    """Retry only final model output errors, always from the original message."""
    for number in range(1, retries + 2):
        if size(message) > provider["max_input_bytes"]:
            raise ValueError("Input limit exceeded before submission")
        if provider.get("authorized") is not True:
            raise ValueError("Missing permission for all model inputs")
        budget.consume()
        call = {"kind": provider["kind"], "requested_model": provider["model"],
                "model": "unknown", "usage": "unknown", "number": number}
        calls.append(call)
        text = send(message, call)
        try:
            return validate(parse_response(output, text))
        except RuleViolation as error:
            call["validation_error"] = error.feedback
            if number > retries:
                raise
            message = dict(message, validation_feedback={
                **error.feedback, "instruction": "Return a complete corrected response."
            })
