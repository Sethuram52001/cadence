"""Local prototype: can n8n resume a queued step without rerunning its work?

Only synthetic data. The scratch database doubles as the publication destination.
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

from cadence import fake
from cadence.n8n.callbacks import notify
from cadence.brief import make_request
from cadence.evaluation import evaluate, prepare
from cadence.guardrails import CallBudget, Policy, decode_document
from cadence.pool import freeze


def execute(step, scenario, attempt, previous=None):
    """Execute a single action. n8n decides whether to dispatch another attempt."""
    if step == "generate" and scenario == "transient" and attempt == 1:
        return "transient", None
    try:
        return "succeeded", _artifact(step, scenario, previous)
    except (ValueError, TypeError, KeyError):
        return "contract", None
    except OSError:
        return "failed", None


def _artifact(step, scenario, previous):
    if step == "ingest":
        source = Path(__file__).resolve().parents[2] / "examples/brief.json"
        data = decode_document(source.read_text(encoding="utf-8"))
        articles, _ = freeze(data)
        request = make_request(data["workflow"], articles, data["shared"]["count"])
        return json.dumps(request)
    if step == "generate":
        request = decode_document(previous)
        provider = fake.FakeProvider(kind="fake", model="first", authorized=True).model_dump()
        plan = prepare(provider, request, retries=0)
        budget = CallBudget(Policy(corrective_retries=0, max_model_calls=1))

        def generate(provider, request, audit):
            response = fake.generate(provider, request, audit)
            return "{}" if scenario == "contract" else response

        return evaluate(provider, generate, request, {}, plan, 0, budget)
    if step == "publish" and previous and previous.startswith("# Technology Brief\n"):
        return previous
    raise ValueError("Invalid prototype action or missing artifact")


def _signal(db, base, key, callback):
    signal = dict(zip(("run_id", "step", "attempt"), key, strict=True))
    try:
        acknowledged = notify(base, callback, signal)
    except ValueError:
        acknowledged = False
    db.execute("SELECT notify_step(%s,%s,%s,%s)", (*key, acknowledged))
    print(json.dumps(dict(signal, acknowledged=acknowledged)), flush=True)
    return acknowledged


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resend", nargs=3, metavar=("RUN_ID", "STEP", "ATTEMPT"))
    args = parser.parse_args(argv)
    import psycopg

    base = os.getenv("N8N_URL", "http://127.0.0.1:15678").rstrip("/")
    try:
        options = psycopg.conninfo.conninfo_to_dict(os.environ["PROTOTYPE_DSN"])
        if options.get("host") not in ("127.0.0.1", "localhost"):
            parser.error("PROTOTYPE_DSN must target loopback")
        # Claim, finish and acknowledgement must each commit independently.
        with psycopg.connect(**options, hostaddr="127.0.0.1", autocommit=True) as db:
            if args.resend:
                run, step, attempt = args.resend
                key = (run, step, int(attempt))
                saved = db.execute(
                    "SELECT callback FROM steps WHERE run_id=%s AND step=%s AND attempt=%s "
                    "AND status NOT IN ('running','queued')", key).fetchone()
                if not saved:
                    parser.error("No completed attempt found")
                return int(not _signal(db, base, key, saved[0]))
            while True:
                row = db.execute("SELECT * FROM claim_step()").fetchone()
                if not row:
                    time.sleep(0.25)
                    continue
                run, step, attempt, scenario, callback, previous = row
                key = (run, step, attempt)
                status, artifact = execute(step, scenario, attempt, previous)
                db.execute("SELECT finish_step(%s,%s,%s,%s,%s)", (*key, status, artifact))
                print(json.dumps({"run_id": run, "step": step, "attempt": attempt,
                                  "status": status}), flush=True)
                if scenario != "silent" or step != "generate":
                    _signal(db, base, key, callback)
    except (KeyError, ValueError, psycopg.Error) as exc:
        print(f"Prototype worker stopped: {type(exc).__name__}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
