import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from cadence.cli import main


def sample(n=6):
    articles = [
        {"title": f"Story {i}", "body": f"Finding {i}. Evidence {i}.",
         "url": f"https://example.org/story/{i}", "published": "2025-01-07T17:00:00Z"}
        for i in range(n)
    ]
    listing = "https://example.org/news"
    return {
        "cutoff": "2025-01-08T08:00:00+00:00",
        "shared": {"count": 5},
        "workflow": {"id": "daily", "publishers": ["Lab"],
                     "primary": ["Engineering"], "secondary": ["Storage"]},
        "listings": [{"publisher": "Lab", "first": listing, "pages": [
            {"url": listing, "next": None, "articles": articles}
        ]}],
        "providers": [{"kind": "fake", "model": "first", "authorized": True}],
    }


def reply(request):
    return {"stories": [{"id": a["id"], "overview": "The finding.", "depth": "Evidence."}
                        for a in request["articles"][:request["count"]]]}


def weekly_reply(request):
    result = reply(request)
    for story in result["stories"]:
        story["depth"] = "The measurements show how the change affects production request latency. " * 11
    return result


def _transport(generate):
    """Serialize fixture objects as a provider would, preserving raw text test cases."""
    def send(provider, request, audit):
        result = generate(provider, request, audit)
        return result if isinstance(result, str) else json.dumps(result)

    return send


class CliTest(unittest.TestCase):
    def setUp(self):
        pressure = patch("subprocess.check_output", side_effect=OSError("unavailable"))
        pressure.start()
        self.addCleanup(pressure.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.output = self.root / "output"

    def run_cli(self, data, adapters=None):
        if adapters is not None:
            adapters = {name: _transport(fn) for name, fn in adapters.items()}
        source = self.root / "input.json"
        source.write_text(json.dumps(data), encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main([str(source), "--output", str(self.output)], adapters=adapters)
        return code, out.getvalue(), err.getvalue()
