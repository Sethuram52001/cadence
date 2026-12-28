"""Local experiment only. One explicit snapshot, one or two independent briefs."""

import argparse
import json
import sys
from pathlib import Path

from . import codex, compatible, fake, ollama
from .batching import minimum_calls
from .brief import make_request
from .evaluation import evaluate, prepare
from .guardrails import CallBudget, Policy, Provider, check_input, decode_document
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


def run(data, output, adapters, *, emit_brief=True):
    output.mkdir(parents=True, exist_ok=True)
    review = {"attempts": [], "status": "ready for review", "recommendation": ""}
    try:
        compare(data, output, adapters, review, emit_brief=emit_brief)
    except (OSError, ValueError) as error:
        review.update(status="inconclusive", reason=str(error))
        print(f"inconclusive: {error}", file=sys.stderr)
    (output / "review.json").write_text(json.dumps(review, indent=2) + "\n", encoding="utf-8")
    return int(review["status"] == "inconclusive")


def compare(data, output, adapters, review, *, emit_brief=True):
    articles, coverage = freeze(data)
    review.update(cutoff=data["cutoff"], coverage=coverage)
    print(json.dumps({"coverage": coverage}), file=sys.stderr)
    providers, request = settings(data, adapters, articles)
    review["sources"] = {
        a["id"]: {"title": a["title"], "url": a["url"]} for a in articles
    }
    workflow = data["workflow"]
    policy = check_input(Policy, {k: workflow[k] for k in Policy.model_fields if k in workflow})
    budget = CallBudget(policy)
    retries = policy.corrective_retries
    for provider in providers:
        if adapters[provider["kind"]] is codex.generate:
            provider["structured_output"] = codex.output_mode(provider.get("structured_output"))
    plans = [prepare(provider, request, retries) for provider in providers]
    budget.require(sum(minimum_calls(steps) for _, steps in plans))
    attempts = review["attempts"]
    for index, (provider, plan) in enumerate(zip(providers, plans), 1):
        kind = provider["kind"]
        attempt = {"kind": kind, "requested_model": provider["model"],
                   "model": "unknown", "usage": "unknown"}
        attempts.append(attempt)
        try:
            brief = evaluate(provider, adapters[kind], request, attempt, plan, retries, budget)
            filename = f"{kind}.md" if len(providers) == 1 else f"{index}-{kind}.md"
            (output / filename).write_bytes(brief.encode())
            if emit_brief:
                sys.stdout.write(brief)
            attempt.update(file=filename, reading_seconds=None, memory_pressure="unknown",
                           selection_notes="", fact_checks="", link_checks="", useful=None)
        except (ValueError, OSError) as error:
            attempt["error"] = str(error)

    summarize(review)


def settings(data, adapters, articles):
    providers = data.get("providers")
    if not isinstance(providers, list) or len(providers) not in (1, 2):
        raise ValueError("Choose one or two providers")
    validated = []
    for provider in providers:
        if not isinstance(provider, dict) or provider.get("authorized") is not True:
            raise ValueError("Missing permission for all model inputs")
        kind = provider.get("kind")
        if not isinstance(kind, str) or kind not in adapters:
            raise ValueError("Unknown provider")
        options = check_input(SETTINGS.get(kind, Provider), provider, label="provider")
        model = options.model
        if not model.strip() or not model.isprintable() or model.startswith("-"):
            raise ValueError("Invalid provider model")
        validated.append(dict(provider, max_input_bytes=options.prompt_limit))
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
