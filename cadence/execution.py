"""Reference execution policy for the controlled-clock prototype."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Literal, Protocol


@dataclass(frozen=True)
class Occurrence:
    workflow: str
    scheduled_at: datetime

    @property
    def id(self) -> str:
        instant = self.scheduled_at.astimezone(timezone.utc).isoformat()
        return f"{self.workflow}:{instant}"


@dataclass(frozen=True)
class Run:
    id: str
    scheduled_at: datetime
    started_at: datetime
    artifact: str | None = None
    status: Literal["generating", "generation_failed", "ready", "publishing", "published"] = "generating"
    delivery_attempts: int = 0


class HistoryUnavailable(ConnectionError):
    pass


class History(Protocol):
    """An authoritative store. Claim and compare-and-set must be atomic."""

    def claim(self, run: Run) -> bool: ...
    def read(self, run_id: str) -> Run: ...
    def update(self, previous: Run, run: Run) -> None: ...


class Destination(Protocol):
    """A destination must deduplicate publishes by stable run ID."""

    def lookup(self, key: str) -> Literal["published", "missing", "unknown"]: ...
    def publish(self, key: str, artifact: str) -> None: ...


class UncertainDelivery(RuntimeError):
    pass


class PublicationInProgress(RuntimeError):
    pass


class ExecutionEngine:
    def __init__(self, history: History, generate: Callable[[str], str], *,
                 clock: Callable[[], datetime]):
        self.history = history
        self.generate = generate
        self.clock = clock

    def accept(self, occurrence: Occurrence) -> Run | None:
        now = self.clock()
        if occurrence.scheduled_at.utcoffset() is None or now.utcoffset() is None:
            raise ValueError("Execution times must include a time zone")
        if occurrence.scheduled_at > now:
            return None
        run = Run(occurrence.id, occurrence.scheduled_at, now)
        if not self.history.claim(run):
            return None
        try:
            artifact = self.generate(run.id)
        except Exception:
            self.history.update(run, replace(run, status="generation_failed"))
            raise
        ready = replace(run, artifact=artifact, status="ready")
        self.history.update(run, ready)
        return ready

    accept_local = accept  # Compatibility with the local execution prototype.

    def deliver(self, run_id: str, destination: Destination, *,
                on_failure: Callable[[Run, Exception], None] | None = None) -> Run:
        run = self.history.read(run_id)
        if run.status == "published":
            return run
        if run.artifact is None:
            raise ValueError("Run has no saved artifact")
        if run.status == "publishing":
            outcome = destination.lookup(run.id)
            if outcome == "published":
                return self._published(run)
            if outcome != "missing":
                raise UncertainDelivery("Destination acceptance could not be verified")

        pending = replace(run, status="publishing", delivery_attempts=run.delivery_attempts + 1)
        self.history.update(run, pending)
        try:
            destination.publish(run.id, run.artifact)
        except Exception as error:
            if on_failure is not None:
                on_failure(pending, error)
            raise
        return self._published(pending)

    def _published(self, run: Run) -> Run:
        published = replace(run, status="published")
        self.history.update(run, published)
        return published
