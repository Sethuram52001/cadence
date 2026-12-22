"""Deterministic adapter for the offline comparison."""

import json
from typing import Literal

from .brief import _line, _LINK
from .guardrails import Provider


class FakeProvider(Provider):
    model: Literal["first", "last"]


def generate(provider, request, audit):
    """Exercise the offline pipeline without making claims about real articles."""
    audit.check(json.dumps(request, ensure_ascii=False))
    audit.confirm_model(provider["model"])
    stories = []
    articles = request["articles"]
    if provider["model"] == "last":
        articles = articles[::-1]
    for article in articles[:request["count"]]:
        body = _line(article["body"])
        if audit.step != "select" or _LINK.search(body):
            # Bounded stand-ins keep the consolidation input small in offline demos.
            summary, detail = "Synthetic finding", "Synthetic evidence."
        else:
            summary, _, detail = body.partition(". ")
        stories.append({"id": article["id"], "overview": summary.rstrip(".") + ".",
                        "depth": detail or summary})
    return json.dumps({"stories": stories})
