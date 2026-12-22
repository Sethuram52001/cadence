"""Temporal orchestration for a local Technology Brief occurrence."""

import asyncio
from datetime import datetime, timedelta

from temporalio import activity, workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from .execution import Destination, ExecutionEngine, Occurrence


@workflow.defn
class LocalOccurrence:
    @workflow.run
    async def run(self, arguments: list[str]) -> str | None:
        run_id = await workflow.execute_activity(
            "cadence.accept_local",
            arguments,
            result_type=str | None,
            start_to_close_timeout=timedelta(minutes=20),
            retry_policy=RetryPolicy(maximum_attempts=1),
        )
        if run_id is None:
            return None
        await workflow.execute_activity(
            "cadence.deliver",
            run_id,
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=RetryPolicy(
                initial_interval=timedelta(seconds=5),
                maximum_attempts=2,
                non_retryable_error_types=["ConnectionError", "UncertainDelivery", "ValueError"],
            ),
        )
        return run_id


class Activities:
    def __init__(self, engine: ExecutionEngine, destination: Destination,
                 workflow_id: str | None = None):
        self.engine = engine
        self.destination = destination
        self.workflow_id = workflow_id

    @activity.defn(name="cadence.accept_local")
    async def accept_local(self, arguments: list[str]) -> str | None:
        workflow_id, scheduled_at = arguments
        if self.workflow_id is not None and workflow_id != self.workflow_id:
            raise ValueError("Occurrence does not match the worker's configured workflow")
        occurrence = Occurrence(workflow_id, datetime.fromisoformat(scheduled_at))
        run = await asyncio.to_thread(self.engine.accept_local, occurrence)
        return run.id if run is not None else None

    @activity.defn(name="cadence.deliver")
    async def deliver(self, run_id: str) -> None:
        await asyncio.to_thread(self.engine.deliver, run_id, self.destination)
