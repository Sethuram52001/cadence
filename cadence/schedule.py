"""Daily workflow schedules shared by the local daemon and remote jobs."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Literal
from zoneinfo import ZoneInfo

from .execution import Destination, ExecutionEngine, History, Occurrence, Run

Runner = Literal["local", "remote"]


@dataclass(frozen=True)
class DailySchedule:
    workflow: str
    at: time
    timezone: str
    owner: Runner

    def __post_init__(self):
        if not self.workflow.strip() or self.owner not in ("local", "remote"):
            raise ValueError("Specify a workflow and a local or remote owner")
        if self.at.tzinfo is not None or self.at.fold:
            raise ValueError("Specify a wall time without a zone or fold")
        ZoneInfo(self.timezone)

    def due(self, now: datetime, runner: Runner, *, day: date | None = None) -> Occurrence | None:
        if now.utcoffset() is None:
            raise ValueError("The clock must include a time zone")
        if runner != self.owner:
            return None
        zone = ZoneInfo(self.timezone)
        day = day or now.astimezone(zone).date()
        scheduled = datetime.combine(day, self.at, zone).astimezone(UTC)
        if scheduled > now or scheduled.astimezone(zone).date() != day:
            return None
        return Occurrence(self.workflow, scheduled)


def run_due(schedule: DailySchedule, runner: Runner, history: History,
            generate: Callable[[Occurrence], str], destination: Callable[[Run], Destination], *,
            clock: Callable[[], datetime], day: date | None = None,
            on_failure: Callable[[Run, Exception], None] | None = None) -> Run | None:
    """Only the winning claim generates and delivers. Recovery is explicit."""
    now = clock()
    occurrence = schedule.due(now, runner, day=day)
    if occurrence is None:
        return None
    engine = ExecutionEngine(history, lambda _: generate(occurrence), clock=lambda: now)
    run = engine.accept(occurrence)
    if run is None:
        return None
    return engine.deliver(run.id, destination(run), on_failure=on_failure)
