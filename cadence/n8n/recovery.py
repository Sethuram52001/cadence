"""Reconcile or retry publication of a saved n8n Technology Brief."""

import argparse
from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from uuid import UUID

from cadence.artifacts import brief_artifact_path
from cadence.editions import edition_for
from cadence.execution import ExecutionEngine, Occurrence, PublicationInProgress, Run, UncertainDelivery
from cadence.notes import BriefDestination

from .daemon import ZONE
from .drafts import read_draft


class RecoveryRequired(ValueError):
    """Explain why recovery requires operator action."""


def _request_matches(request: str, day, edition) -> bool:
    if request == edition.request_id(day):
        return True
    try:
        identity = UUID(request)
    except ValueError:
        return False
    return identity.version == 4 and str(identity) == request


def _saved_draft(run: Run, work: Path, generated_artifacts, edition, *, scheduled_only=False) -> tuple[bytes, bool]:
    if not run.artifact or run.status not in {
        "ready", "publishing", "retryable_publication", "partial_success", "published",
    }:
        raise RecoveryRequired("Run has no generated brief to recover")
    if run.scheduled_at.utcoffset() is None or run.started_at.utcoffset() is None:
        raise RecoveryRequired("Run has no usable date")
    day = run.scheduled_at.astimezone(ZONE).date()
    if day != run.started_at.astimezone(ZONE).date():
        raise RecoveryRequired("Run started outside its publication date")
    requests = generated_artifacts(run.artifact)
    if (len(requests) != 1 or not _request_matches(requests[0], day, edition)
            or (scheduled_only and requests[0] != edition.request_id(day))):
        raise RecoveryRequired("No unique n8n generation record matches this brief")
    expected = brief_artifact_path(work.resolve() / requests[0], run.id)
    if Path(run.artifact) != expected or expected.resolve() != expected or not expected.is_file():
        raise RecoveryRequired("Saved brief is missing or has an unexpected path")
    try:
        return read_draft(expected, edition=edition)
    except (OSError, ValueError):
        raise RecoveryRequired("Saved brief or integrity receipt cannot be verified") from None


def recover_publication(history, generated_artifacts, storage, work: Path, run_id: str, *,
                        confirmed_absent: bool = False, publication_history_enabled: bool = True) -> Run:
    """Reconcile delivery under the original run before sending anything."""
    return _recover(history, generated_artifacts, storage, work, run_id, confirmed_absent,
                    publication_history_enabled)


def resume_first_publication(history, generated_artifacts, storage, work: Path, occurrence: Occurrence) -> Run:
    """Complete an interrupted handoff after claiming the original scheduled publish action."""
    return _recover(history, generated_artifacts, storage, work, occurrence.id,
                    confirmed_absent=False, publication_history_enabled=True, scheduled=occurrence)


def _recover(history, generated_artifacts, storage, work, run_id, confirmed_absent,
             publication_history_enabled, *, scheduled=None):
    with history.publication_lock(run_id):
        run = history.read(run_id)
        edition = edition_for(run.id.partition(":")[0])
        if scheduled and (run.id != scheduled.id or run.scheduled_at != scheduled.scheduled_at
                          or run.status not in {"ready", "partial_success"} or run.delivery_attempts != 0):
            raise RecoveryRequired("No unattempted publication for this scheduled run")
        content, verified = _saved_draft(
            run, work, generated_artifacts, edition, scheduled_only=scheduled is not None,
        )
        if scheduled and not verified:
            raise RecoveryRequired("Resuming publication requires a verified integrity receipt")
        day = run.scheduled_at.astimezone(ZONE).date()
        destination = BriefDestination(storage, day, content, confirmed_absent, edition=edition)
        outcome = destination.readback()
        if outcome == "published":
            if run.status == "published":
                return run
            published = replace(run, status="published")
            history.update(run, published)
            return published
        if outcome == "conflicting":
            raise UncertainDelivery("The dated Storage object differs from the saved brief")
        if outcome != "absent_or_denied" or run.status == "published":
            raise UncertainDelivery("Unable to verify delivery. Inspect the dated Storage object")
        # A queued first delivery can only create. A prior send still requires
        # independent confirmation because Storage can mask denied reads.
        if not scheduled and not confirmed_absent:
            raise UncertainDelivery("Confirm the dated object is absent before using --confirmed-absent")
        if not verified:
            raise RecoveryRequired("Saved brief predates integrity receipts. Inspect the original artifact and Storage")

        def failure(pending, error):
            history.record_publication_failure(pending.id, pending.delivery_attempts, type(error).__name__)
            if publication_history_enabled:
                engine.mark_partial(pending.id)

        def unexpected_generation(_):
            raise AssertionError("Publication recovery cannot generate a brief")

        engine = ExecutionEngine(history, unexpected_generation, clock=lambda: datetime.now(timezone.utc))
        origin = "manual" if publication_history_enabled else None
        if scheduled:
            # No delivery was started. Permit a first create after another
            # lookup if the interruption recorded partial success.
            destination = BriefDestination(storage, day, content, confirmed_absent=True, edition=edition)
            origin = "initial"
        return engine.deliver(run.id, destination, on_failure=failure, delivery_origin=origin)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", help="Cadence occurrence ID from the worker log")
    parser.add_argument("--confirmed-absent", action="store_true",
                        help="Allow upload only after independently verifying the dated object is absent")
    args = parser.parse_args(argv)
    try:
        from cadence.postgres_history import PostgresHistory
        from .keychain import credentials
        from .supabase import HOME, open_worker_db, publication_history_available, publisher_storage, worker_dsn

        params = json.loads((HOME / "connection.json").read_text())
        if (HOME / "installed").read_text() != params["project"]:
            raise RuntimeError("Check the configured Supabase installation")
        worker, key, publisher = credentials(params["project"])
        history = PostgresHistory(worker_dsn(params, worker))
        with open_worker_db(params, worker, autocommit=True) as queue:
            publication_history_enabled = publication_history_available(queue)

            def generated_artifacts(path):
                return [row[0] for row in queue.execute(
                    "SELECT DISTINCT run_id FROM cadence.steps "
                    "WHERE step = 'generate' AND status = 'succeeded' AND artifact = %s", (path,)
                ).fetchall()]

            with publisher_storage(params, key, publisher) as storage:
                run = recover_publication(history, generated_artifacts, storage, HOME / "results",
                                          args.run_id, confirmed_absent=args.confirmed_absent,
                                          publication_history_enabled=publication_history_enabled)
    except (RecoveryRequired, PublicationInProgress, UncertainDelivery) as error:
        print(f"Publication recovery stopped. {error}", file=sys.stderr)
        return 1
    except (Exception, SystemExit) as error:
        print(f"Publication recovery stopped ({type(error).__name__}). "
              "Inspect the worker log, saved brief and dated Storage object.", file=sys.stderr)
        return 1
    print(json.dumps({"id": run.id, "status": run.status, "attempts": run.delivery_attempts}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
