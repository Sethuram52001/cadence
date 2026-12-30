"""Check a serialized prompt against the snapshot before handing it to a transport."""

import json
import subprocess
import sys
import time
from copy import deepcopy
from hashlib import sha256

from . import batching
from .editions import DAILY, WEEKLY
from .brief import BriefRequest, BriefResponse, SCHEMA, render, validate
from .guardrails import ProviderUnavailable, check_input, decode_document, run_step, size


class Submission:
    def __init__(self, frozen, attempt, schema, deadline=None):
        self.schema = schema
        self.frozen = frozen
        self.attempt = attempt
        self.step = attempt["step"]
        self.deadline = deadline

    def timeout(self, default):
        if self.deadline is None:
            return default
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise ProviderUnavailable("Generation time limit reached")
        return min(default, remaining)

    def confirm_model(self, model):
        if model != self.attempt["requested_model"]:
            raise ValueError("Provider reported a different model")
        self.attempt["model"] = model

    def usage(self, input_tokens=None, output_tokens=None):
        counts = {"input_tokens": input_tokens, "output_tokens": output_tokens}
        self.attempt["usage"] = {
            k: v for k, v in counts.items() if type(v) is int and v >= 0
        } or "unknown"

    def check(self, payload):
        submitted = decode_document(payload)
        # Python equality treats True, 1 and 1.0 as equivalent.
        if ("body_sha256" in self.attempt
                or json.dumps(submitted, sort_keys=True) != json.dumps(self.frozen, sort_keys=True)):
            raise ValueError("Unexpected or changed full-text submission")
        self.attempt["body_sha256"] = {
            a["id"]: sha256(a["body"].encode()).hexdigest() for a in submitted["articles"]
        }
        return payload


def _mac_pressure_level():
    if sys.platform == "darwin":
        try:
            return int(subprocess.check_output(
                ["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"],
                stderr=subprocess.DEVNULL, timeout=2,
            ))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return "unknown"


def _call(provider, generate, frozen, attempt, deadline):
    request = deepcopy(frozen)
    audit = Submission(frozen, attempt, SCHEMA, deadline)
    pressure = {"before": _mac_pressure_level()}
    started = time.monotonic()
    try:
        response = generate(provider, request, audit)
    except TimeoutError:
        raise ProviderUnavailable("Provider timed out") from None
    finally:
        attempt["elapsed_seconds"] = time.monotonic() - started
        pressure["after"] = _mac_pressure_level()
        attempt["mac_pressure_level"] = pressure
        print(json.dumps({k: v for k, v in attempt.items() if k != "body_sha256"}), file=sys.stderr)
    if "body_sha256" not in attempt or request != frozen:
        raise ValueError("Missing or changed full-text submission")
    return response


def _message(provider, payload):
    message = dict(payload)
    if provider.get("structured_output") == "prompt":
        message["output_schema"] = SCHEMA
        message["instructions"] += " Return only one JSON document matching output_schema."
    return message


def prepare(provider, request, retries):
    check_input(BriefRequest, request)
    limit = provider["max_input_bytes"]
    # Keep enough room for feedback even if the original filled a batch.
    overhead = size(_message(provider, request)) - size(request)
    limit -= overhead + (256 if retries else 0)
    plan = batching.plan(request, limit)
    for _, payload in plan:
        check_input(BriefRequest, payload)
    return limit, plan


def _total_usage(calls):
    # Partial totals could be mistaken for the full cost of the comparison.
    usage = {}
    for key in ("input_tokens", "output_tokens"):
        if all(key in call["usage"] for call in calls):
            usage[key] = sum(call["usage"][key] for call in calls)
    return usage or "unknown"


def evaluate(provider, generate, frozen, attempt, prepared, retries, budget, *, deadline=None, edition=DAILY):
    limit, plan = prepared
    calls = attempt["calls"] = []

    def invoke(step, payload, *, max_note_bytes=None):
        check_input(BriefRequest, payload)

        def send(message, call):
            call["step"] = step
            return _call(provider, generate, message, call, deadline)

        def check_stories(response):
            return validate(response, payload["articles"], payload["count"],
                            max_note_bytes=max_note_bytes, weekly_selection=edition == WEEKLY and step == "select")

        return run_step(_message(provider, payload), output=BriefResponse,
                        validate=check_stories, send=send, retries=retries,
                        calls=calls, provider=provider, budget=budget)

    try:
        stories = batching.execute(frozen, plan, limit, invoke)
    finally:
        if calls:
            attempt["model"] = calls[-1]["model"]
            attempt["elapsed_seconds"] = sum(call["elapsed_seconds"] for call in calls)
            attempt["usage"] = _total_usage(calls)
    articles = frozen["articles"]
    attempt["body_sha256"] = {
        article["id"]: sha256(article["body"].encode()).hexdigest() for article in articles
    }
    attempt["selected_ids"] = [story["id"] for story in stories]
    return render(articles, stories, edition=edition)
