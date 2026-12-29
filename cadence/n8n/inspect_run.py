"""Inspect queue evidence for a single n8n request."""
import argparse
from datetime import UTC, datetime
import json
import sys

from .callbacks import callback_execution_id
from .supabase import publication_history_available
from .worker import GENERATION_WAIT, PORT, WORKFLOW_WAIT


def inspect_run(queue, run_id, *, now, output, extended_generation=False):
    rows = queue.execute(
        """SELECT s.step, s.attempt, s.status, s.acknowledged, s.enqueued_at,
                  s.artifact IS NOT NULL, s.callback, r.id, r.status
           FROM cadence.steps AS s
           LEFT JOIN cadence.execution_runs AS r
             ON s.step IN ('generate', 'publish') AND r.artifact = s.artifact
           WHERE s.run_id = %s
           ORDER BY s.enqueued_at, s.step, s.attempt""",
        (run_id,),
    ).fetchall()
    print(f"n8n request {run_id}", file=output)
    if not rows:
        print("No queue entries. Check n8n Executions and the worker log.", file=output)
        return False
    successor = {"ingest": "generate", "generate": "publish"}
    recorded_attempts = {(step, attempt) for step, attempt, *_ in rows}
    occurrences = set()
    for step, attempt, status, acknowledged, enqueued, has_artifact, callback, occurrence, delivery in rows:
        print(f"{step} attempt {attempt}: {status} (queued {enqueued.isoformat()})", file=output)
        if callback:
            try:
                child = callback_execution_id(f"http://127.0.0.1:{PORT}", callback)
            except ValueError:
                print("  Child execution ID unavailable. Check n8n Executions.", file=output)
            else:
                print(f"  n8n child execution {child}. Follow its parent link in n8n.", file=output)
        if has_artifact:
            print("  Artifact reference recorded.", file=output)
        if occurrence and occurrence not in occurrences:
            occurrences.add(occurrence)
            status_label = "Partial Success" if delivery == "partial_success" else delivery
            print(f"  Cadence occurrence {occurrence}: {status_label}.", file=output)
        if status not in {"queued", "running"} and not acknowledged:
            print("  Callback acknowledgement missing. Check the child execution.", file=output)
            if status == "succeeded" and (successor.get(step), 1) in recorded_attempts:
                print("  n8n already enqueued the next step.", file=output)
            elif status == "transient" and (step, attempt + 1) in recorded_attempts:
                print(f"  n8n already enqueued {step} attempt {attempt + 1}.", file=output)
            else:
                print("  Review before attempting recovery.", file=output)
        wait = GENERATION_WAIT if extended_generation and step == "generate" else WORKFLOW_WAIT
        if now - enqueued >= wait:
            if status == "running":
                print("  Past the workflow wait window. The worker may still be active."
                      " Check its log before recovery.", file=output)
            elif status == "queued":
                print("  Past the workflow wait window. Check for an orphaned wait in n8n.",
                      file=output)
    if occurrences and publication_history_available(queue):
        run_ids = sorted(occurrences)
        attempts = queue.execute(
            """SELECT a.run_id, a.attempt, a.origin, f.reason
               FROM cadence.publication_attempts AS a
               LEFT JOIN cadence.publication_failures AS f USING (run_id, attempt)
               WHERE a.run_id = ANY(%s)
               UNION ALL
               SELECT run_id, delivery_attempts, NULL, NULL
               FROM cadence.publication_partial_successes
               WHERE run_id = ANY(%s)
               ORDER BY run_id, attempt, origin NULLS LAST""",
            (run_ids, run_ids),
        ).fetchall()
        for occurrence, attempt, origin, reason in attempts:
            if origin is None:
                detail = f"Previously recorded Partial Success after {attempt} delivery attempts"
            else:
                detail = f"Delivery attempt {attempt} ({origin}): {reason or 'no failure recorded'}"
            print(f"  {occurrence} | {detail}.", file=output)
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", help="n8n request ID from the worker log")
    args = parser.parse_args(argv)
    from .keychain import credentials
    from .supabase import EXTENDED_GENERATION_MARKER, HOME, open_worker_db

    try:
        params = json.loads((HOME / "connection.json").read_text())
        worker, _, _ = credentials(params["project"])
        with open_worker_db(params, worker) as queue:
            found = inspect_run(
                queue, args.run_id, now=datetime.now(UTC), output=sys.stdout,
                extended_generation=(HOME / EXTENDED_GENERATION_MARKER).is_file(),
            )
    except (Exception, SystemExit) as error:
        print(f"Queue inspection unavailable ({type(error).__name__})."
              " Check the Supabase connection and Keychain setup.", file=sys.stderr)
        return 1
    return 0 if found else 1


if __name__ == "__main__":
    raise SystemExit(main())
