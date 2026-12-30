"""Local experiment only. One explicit snapshot, one or two independent briefs."""

import argparse
import json
import sys
import time
from pathlib import Path

from . import codex, compatible, fake, ollama
from .batching import minimum_calls
from .brief import make_request, render
from .editions import DAILY, WEEKLY, edition_for, story_target
from .evaluation import evaluate, prepare
from .guardrails import CallBudget, Policy, Provider, ProviderUnavailable, check_input, decode_document
from .pool import freeze

PROVIDERS = {"fake": fake.generate, "ollama": ollama.generate, "codex": codex.generate,
             "compatible": compatible.generate}
SETTINGS = {"fake": fake.FakeProvider, "ollama": ollama.OllamaProvider, "codex": Provider}


def main(argv=None, *, adapters=None):
    if sys.version_info < (3, 15):
        print("Cadence requires Python 3.15 or newer.", file=sys.stderr)
        return 1
    parser = argparse.ArgumentParser(description="Generate a Technology Brief from a local export.")
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        data = decode_document(args.input.read_text(encoding="utf-8"))
        return run(data, args.output, PROVIDERS if adapters is None else adapters)
    except (OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


def run(data, output, adapters, *, emit_brief=True, time_limit=None, primary_time_limit=None):
    output.mkdir(parents=True, exist_ok=True)
    review = {"attempts": [], "status": "ready for review", "recommendation": ""}
    try:
        compare(data, output, adapters, review, emit_brief=emit_brief, time_limit=time_limit,
                primary_time_limit=primary_time_limit)
    except (OSError, ValueError) as error:
        review.update(status="inconclusive", reason=str(error))
        print(f"inconclusive: {error}", file=sys.stderr)
    (output / "review.json").write_text(json.dumps(review, indent=2) + "\n", encoding="utf-8")
    return int(review["status"] == "inconclusive")


def compare(data, output, adapters, review, *, emit_brief=True, time_limit=None, primary_time_limit=None):
    deadline = None if time_limit is None else time.monotonic() + time_limit
    articles, coverage = freeze(data)
    review.update(cutoff=data["cutoff"], coverage=coverage)
    print(json.dumps({"coverage": coverage}), file=sys.stderr)
    edition = edition_for(data["workflow"]["id"])
    providers, request = settings(data, adapters, articles, edition=edition)
    fallback = data.get("fallback_provider")
    if fallback is not None and len(providers) != 1:
        raise ValueError("A fallback requires exactly one primary provider")
    review["sources"] = {
        a["id"]: {"title": a["title"], "url": a["url"]} for a in articles
    }
    workflow = data["workflow"]
    policy = check_input(Policy, {k: workflow[k] for k in Policy.model_fields if k in workflow})
    budget = CallBudget(policy)
    retries = policy.corrective_retries

    def plan_provider(provider):
        if adapters[provider["kind"]] is codex.generate:
            provider["structured_output"] = codex.output_mode(provider.get("structured_output"))
        return prepare(provider, request, retries)

    if edition == WEEKLY and not articles:
        brief = render([], [], edition=edition)
        (output / "weekly.md").write_bytes(brief.encode())
        if emit_brief:
            sys.stdout.write(brief)
        return

    plans = [plan_provider(provider) for provider in providers]
    budget.require(sum(minimum_calls(steps) for _, steps in plans))
    attempts = review["attempts"]

    def generate_brief(provider, plan, index, deadline, role):
        kind = provider["kind"]
        attempt = {"kind": kind, "requested_model": provider["model"],
                   "model": "unknown", "usage": "unknown"}
        if fallback is not None:
            attempt["role"] = role
        attempts.append(attempt)
        try:
            brief = evaluate(provider, adapters[kind], request, attempt, plan, retries, budget,
                             deadline=deadline, edition=edition)
            filename = f"{kind}.md" if len(providers) == 1 else f"{index}-{kind}.md"
            (output / filename).write_bytes(brief.encode())
            if emit_brief:
                sys.stdout.write(brief)
            attempt.update(file=filename, reading_seconds=None, memory_pressure="unknown",
                           selection_notes="", fact_checks="", link_checks="", useful=None)
        except (ValueError, OSError) as error:
            attempt["error"] = str(error)
            return error

    primary_deadline = deadline
    if deadline is not None and fallback is not None:
        primary_deadline -= time_limit - (primary_time_limit or time_limit / 2)
    for index, (provider, plan) in enumerate(zip(providers, plans), 1):
        error = generate_brief(provider, plan, index, primary_deadline, "primary")
        if fallback is not None and isinstance(error, ProviderUnavailable):
            reserve = provider_settings(fallback, adapters)
            if (reserve["kind"], reserve["model"]) == (provider["kind"], provider["model"]):
                raise ValueError("The fallback must differ from the primary model")
            plan = plan_provider(reserve)
            budget.require(minimum_calls(plan[1]))
            if generate_brief(reserve, plan, index, deadline, "fallback") is None:
                return
    summarize(review)


def settings(data, adapters, articles, *, edition=DAILY):
    providers = data.get("providers")
    if not isinstance(providers, list) or len(providers) not in (1, 2):
        raise ValueError("Choose one or two providers")
    validated = [provider_settings(provider, adapters) for provider in providers]
    if edition == WEEKLY:
        count = story_target(data, len(articles))
    else:
        shared = data.get("shared", {})
        if not isinstance(shared, dict):
            raise ValueError("Invalid shared settings")
        count = data["workflow"].get("count", shared.get("count"))
        if type(count) is not int or not 1 <= count <= len(articles):
            raise ValueError("Invalid article count for eligible pool")
    request = make_request(data["workflow"], articles, count)
    if len(providers) == 2 and len(articles) <= max(5, count):
        raise ValueError("Comparison requires more eligible articles than the selection count")
    return validated, request


def provider_settings(provider, adapters):
    if not isinstance(provider, dict) or provider.get("authorized") is not True:
        raise ValueError("Missing permission for all model inputs")
    kind = provider.get("kind")
    if not isinstance(kind, str) or kind not in adapters:
        raise ValueError("Unknown provider")
    options = check_input(SETTINGS.get(kind, Provider), provider, label="provider")
    model = options.model
    if not model.strip() or not model.isprintable() or model.startswith("-"):
        raise ValueError("Invalid provider model")
    return dict(provider, max_input_bytes=options.prompt_limit)


def summarize(review):
    attempts = review["attempts"]
    failures = [a["error"] for a in attempts if "error" in a]
    if failures:
        raise ValueError(" / ".join(failures))
    if len(attempts) == 2:
        shared = set(attempts[0]["selected_ids"]) & set(attempts[1]["selected_ids"])
        review["shared_ids"] = sorted(shared)
        for attempt in attempts:
            attempt["unique_ids"] = sorted(set(attempt["selected_ids"]) - shared)
