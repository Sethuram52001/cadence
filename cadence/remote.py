"""Run one due Technology Brief from feeds or a dated export and publish it privately."""

import argparse
import http.client
import json
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from .execution import HistoryUnavailable, Run
from .guardrails import decode_document
from .ingest import FeedError, collect
from .notes import BriefDestination, PublicationHistory, SupabaseStorage, required
from .schedule import DailySchedule, run_due
from .artifacts import BriefArtifacts


def run_brief(schedule: DailySchedule, root: Path, history: PublicationHistory,
              storage, *, clock: Callable[[], datetime], day: date | None = None,
              feeds: Path | None = None, fetch=None) -> Run | None:
    zone = ZoneInfo(schedule.timezone)

    def generate(occurrence):
        day = occurrence.scheduled_at.astimezone(zone).date()
        files = BriefArtifacts(root, root / f"{day}.json", schedule.workflow)
        if feeds is not None:
            config = decode_document(feeds.read_text(encoding="utf-8"))
            workflow = config.get("workflow") if isinstance(config, dict) else None
            if not isinstance(workflow, dict) or workflow.get("id") != schedule.workflow:
                raise ValueError("Feed workflow does not match the scheduled job")
            data = collect(config, occurrence.scheduled_at, fetch=fetch)
            return files.generate_export(occurrence.id, data, cutoff=occurrence.scheduled_at)
        return files.generate(occurrence.id, cutoff=occurrence.scheduled_at)

    def destination(run):
        day = run.scheduled_at.astimezone(zone).date()
        content = Path(run.artifact).read_bytes()
        return BriefDestination(storage, day, content, confirmed_absent=False)

    def record_failure(run, error):
        history.record_publication_failure(run.id, run.delivery_attempts, type(error).__name__)

    return run_due(schedule, "remote", history, generate, destination,
                   clock=clock, day=day, on_failure=record_failure)


def main(argv=None, *, history=None, storage=None, clock=lambda: datetime.now(UTC)) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workflow")
    parser.add_argument("root", type=Path, help="Private workspace with YYYY-MM-DD.json exports")
    parser.add_argument("--at", type=time.fromisoformat, required=True)
    parser.add_argument("--zone", required=True, help="IANA time zone")
    parser.add_argument("--day", type=date.fromisoformat, help="Original scheduled date in the schedule zone")
    parser.add_argument("--feeds", type=Path, help="Collect from a trusted feed configuration")
    args = parser.parse_args(argv)
    try:
        schedule = DailySchedule(args.workflow, args.at, args.zone, "remote")
        now = clock()
        occurrence = schedule.due(now, "remote", day=args.day)
        if occurrence is None:
            print(json.dumps({"status": "not_due"}))
            return 0
        if history is None:
            from .postgres_history import PostgresHistory
            history = PostgresHistory(required("CADENCE_DATABASE_URL"))
        if storage is None:
            storage = SupabaseStorage(required("CADENCE_SUPABASE_PROJECT"),
                                      required("CADENCE_SUPABASE_PUBLISHABLE_KEY"),
                                      required("CADENCE_PUBLISHER_ACCESS_TOKEN"))
        run = run_brief(schedule, args.root, history, storage, clock=lambda: now, day=args.day,
                        feeds=args.feeds)
        if run is None:
            existing = history.read(occurrence.id)
            print(json.dumps({"id": existing.id, "status": "duplicate",
                              "previous_status": existing.status}))
            return int(existing.status != "published")
        print(json.dumps({"id": run.id, "status": run.status}))
        return 0
    except FeedError as error:
        print(f"Collection failed: {error}", file=sys.stderr)
        return 1
    except HistoryUnavailable:
        print("Cadence history is unavailable. Check the database before retrying.", file=sys.stderr)
        return 1
    except (ImportError, ValueError, KeyError, OSError, RuntimeError, http.client.HTTPException) as error:
        print(f"Remote job failed ({type(error).__name__}). Check configuration and history.",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
