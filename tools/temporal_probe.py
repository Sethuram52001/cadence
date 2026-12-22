"""Run the same execution cases against an isolated Temporal development server."""

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from temporalio.client import WorkflowFailureError
from temporalio.exceptions import ActivityError, ApplicationError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from cadence.execution import ExecutionEngine
from cadence.temporal_execution import Activities, LocalOccurrence
from tests.test_execution import History


async def check(env, output):
    due = datetime(2026, 12, 20, 8, tzinfo=timezone.utc)
    now = due.replace(hour=12)
    arguments = ["daily", due.isoformat()]
    history = History()
    accepted = {}
    interrupted = Event()
    generated = 0

    def generate(run_id):
        nonlocal generated
        generated += 1
        artifact = output / "brief.md"
        artifact.write_text("# Prototype brief\n", encoding="utf-8")
        return str(artifact)

    class Destination:
        def lookup(self, key):
            return "published" if key in accepted else "missing"

        def publish(self, key, artifact):
            if key in accepted:
                raise AssertionError("Duplicate publication")
            accepted[key] = Path(artifact).read_text(encoding="utf-8")
            interrupted.set()
            raise InterruptedError("Simulated lost acknowledgment")

    destination = Destination()

    def worker():
        activities = Activities(ExecutionEngine(history, generate, clock=lambda: now),
                                destination)
        return Worker(env.client, task_queue="cadence-prototype",
                      workflows=[LocalOccurrence],
                      activities=[activities.accept_local, activities.deliver])

    async with worker():
        history.available = False
        try:
            await env.client.execute_workflow(
                LocalOccurrence.run, arguments, id="history-outage", task_queue="cadence-prototype"
            )
        except WorkflowFailureError as error:
            assert isinstance(error.cause, ActivityError)
            assert isinstance(error.cause.cause, ApplicationError)
            assert error.cause.cause.type == "ConnectionError"
            assert not history.runs and generated == 0
        else:
            raise AssertionError("Expected history outage to fail")
        history.available = True
        assert generated == 0
        handle = await env.client.start_workflow(
            LocalOccurrence.run, arguments, id="wake-catch-up", task_queue="cadence-prototype"
        )
        if not await asyncio.to_thread(interrupted.wait, 20):
            raise AssertionError("Delivery did not reach the restart point")

    pending, = history.runs.values()
    assert pending.status == "publishing" and pending.delivery_attempts == 1
    async with worker():
        run_id = await asyncio.wait_for(handle.result(), timeout=25)
        run = history.read(run_id)
        assert (run.scheduled_at, run.started_at) == (due, now)
        assert run.status == "published" and run.delivery_attempts == 1
        assert accepted == {run_id: "# Prototype brief\n"} and generated == 1
        duplicate = await env.client.execute_workflow(
            LocalOccurrence.run, arguments, id="second-wake", task_queue="cadence-prototype"
        )
        assert duplicate is None and generated == 1
    print("Passed Temporal outage, catch-up, worker restart and delivery reconciliation")


async def main():
    with TemporaryDirectory(prefix="cadence-temporal-") as directory:
        output = Path(directory)
        env = await WorkflowEnvironment.start_local(download_dest_dir=str(output))
        async with env:
            await asyncio.wait_for(check(env, output), timeout=65)


if __name__ == "__main__":
    asyncio.run(main())
