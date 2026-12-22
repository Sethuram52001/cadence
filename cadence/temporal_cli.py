"""Start a Temporal worker, submit a due occurrence, or read its SQL history."""

import argparse
import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys

from temporalio.client import Client, WorkflowFailureError
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError
from temporalio.worker import Worker

from .execution import ExecutionEngine, Occurrence
from .postgres_history import PostgresHistory
from .temporal_artifacts import BriefArtifacts
from .temporal_execution import Activities, LocalOccurrence


def _history() -> PostgresHistory:
    dsn = os.getenv("CADENCE_DATABASE_URL")
    if not dsn:
        raise ValueError("Set CADENCE_DATABASE_URL for the shared history database")
    return PostgresHistory(dsn)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _occurrence(args) -> Occurrence:
    scheduled = datetime.fromisoformat(args.scheduled_at)
    if scheduled.utcoffset() is None:
        raise ValueError("Scheduled time must include a time zone")
    return Occurrence(args.workflow_id, scheduled)


async def run(args) -> None:
    if args.command == "status":
        print(json.dumps(asdict(_history().read(_occurrence(args).id)),
                         default=datetime.isoformat))
        return
    if args.command == "submit":
        occurrence = _occurrence(args)
        if occurrence.scheduled_at > _now():
            raise ValueError("Submit a due occurrence")
    client = await Client.connect(args.address, namespace=args.namespace)
    if args.command == "worker":
        files = BriefArtifacts(args.output, args.input, args.workflow_id)
        engine = ExecutionEngine(_history(), files.generate, clock=_now)
        activities = Activities(engine, files, workflow_id=args.workflow_id)
        await Worker(client, task_queue=args.task_queue, workflows=[LocalOccurrence],
                     activities=[activities.accept_local, activities.deliver]).run()
        return
    try:
        handle = await client.start_workflow(
            LocalOccurrence.run, [occurrence.workflow, occurrence.scheduled_at.isoformat()],
            id=occurrence.id, task_queue=args.task_queue,
            id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE_FAILED_ONLY,
        )
    except WorkflowAlreadyStartedError:
        handle = client.get_workflow_handle(occurrence.id)
    print(handle.id, flush=True)
    if args.wait:
        result = await handle.result()
        if result is None:
            raise ValueError("Occurrence already claimed in Cadence history")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--address", default="127.0.0.1:7233")
    parser.add_argument("--namespace", default="default")
    parser.add_argument("--task-queue", default="cadence-brief")
    commands = parser.add_subparsers(dest="command", required=True)
    worker = commands.add_parser("worker")
    worker.add_argument("workflow_id")
    worker.add_argument("input", type=Path)
    worker.add_argument("--output", required=True, type=Path)
    for command in ("submit", "status"):
        entry = commands.add_parser(command)
        entry.add_argument("workflow_id")
        entry.add_argument("--scheduled-at", required=True)
        if command == "submit":
            entry.add_argument("--wait", action="store_true")
    try:
        asyncio.run(run(parser.parse_args(argv)))
    except (ValueError, KeyError, ConnectionError, WorkflowFailureError, RPCError) as error:
        print(f"Temporal request failed: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
