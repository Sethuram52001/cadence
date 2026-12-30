"""Explicitly retry today's scheduled occurrence after an expired, unclaimed ingest."""

import argparse
from datetime import date, datetime
import json
import sys

from . import callbacks
from .worker import PORT, WORKFLOW_WAIT


def verify_expired_ingest(queue, request_id, child_terminated, *, now):
    rows = queue.execute(
        """SELECT step, attempt, scenario, status, callback, artifact, acknowledged, enqueued_at
           FROM cadence.steps WHERE run_id = %s""",
        (request_id,),
    ).fetchall()
    if len(rows) != 1:
        raise RuntimeError("The old request must contain only one unclaimed ingest attempt.")
    step, attempt, scenario, status, callback, artifact, acknowledged, enqueued_at = rows[0]
    if (step, attempt, scenario, status, artifact, acknowledged) != (
        "ingest", 1, "live", "queued", None, None,
    ):
        raise RuntimeError("The old request has already advanced. Inspect its execution.")
    if now - enqueued_at < WORKFLOW_WAIT:
        raise RuntimeError("The old ingest has not passed the n8n wait limit.")
    try:
        child_id = callbacks.callback_execution_id(f"http://127.0.0.1:{PORT}", callback)
    except ValueError:
        raise RuntimeError("Cannot identify the old n8n child execution.") from None
    if not child_terminated(child_id):
        raise RuntimeError("The old n8n child execution is not confirmed stopped.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    from cadence.editions import DAILY, WEEKLY

    parser.add_argument("--edition", choices=(DAILY.prefix, WEEKLY.prefix), default=DAILY.prefix)
    args = parser.parse_args(argv)
    edition = WEEKLY if args.edition == WEEKLY.prefix else DAILY

    from .daemon import AT, ZONE, due_slot, first_day_path
    from .keychain import credentials
    from .supabase import HOME, main as run_setup

    try:
        params = json.loads((HOME / "connection.json").read_text())
        first_day = date.fromisoformat(first_day_path(HOME, edition).read_text())
        slot = due_slot(datetime.now(ZONE), AT, first_day, edition=edition)
        if slot is None:
            print("There is no eligible scheduled occurrence today.", file=sys.stderr)
            return 1
        run_setup(None, *credentials(params["project"]), scheduled=slot, retry_unclaimed=True)
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        print(f"Recovery unavailable ({type(error).__name__}). Check the local setup and Keychain.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
