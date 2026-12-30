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
    status: Literal[
        "generating", "generation_failed", "ready", "publishing",
        "retryable_publication", "partial_success", "published",
    ] = "generating"
    delivery_attempts: int = 0


class HistoryUnavailable(ConnectionError):
    pass


class History(Protocol):
    """An authoritative store. Claim and compare-and-set must be atomic."""

    def claim(self, run: Run) -> bool: ...
    def read(self, run_id: str) -> Run: ...
    def update(self, previous: Run, run: Run) -> None: ...


DeliveryOrigin = Literal["initial", "automatic", "manual"]


class Destination(Protocol):
    """A destination must deduplicate publishes by stable run ID."""

    def lookup(self, key: str) -> Literal["published", "missing", "unknown"]: ...
    def publish(self, key: str, artifact: str) -> None: ...


class UncertainDelivery(RuntimeError):
    pass


class PublicationInProgress(RuntimeError):
    pass


class RetryablePublication(RuntimeError):
    """A create-only publication request was explicitly rejected and can be retried."""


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
                on_failure: Callable[[Run, Exception], None] | None = None,
                delivery_origin: DeliveryOrigin | None = None) -> Run:
        run = self.history.read(run_id)
        if run.status == "published":
            return run
        if run.artifact is None:
            raise ValueError("Run has no saved artifact")
        if delivery_origin == "initial" and (run.status not in {"ready", "partial_success"}
                                             or run.delivery_attempts != 0):
            raise UncertainDelivery("Initial publication requires a saved draft with no prior attempts")
        if delivery_origin == "automatic" and run.status != "retryable_publication":
            raise UncertainDelivery("Automatic publication requires a confirmed rejection")
        if run.status in {"publishing", "partial_success", "retryable_publication"}:
            lookup = destination.lookup
            if delivery_origin == "automatic":
                lookup = getattr(destination, "lookup_after_rejection", lookup)
            outcome = lookup(run.id)
            if outcome == "published":
                return self._published(run)
            if outcome != "missing":
                raise UncertainDelivery("Destination acceptance could not be verified")

        pending = replace(run, status="publishing", delivery_attempts=run.delivery_attempts + 1)
        if delivery_origin is None:
            self.history.update(run, pending)
        else:
            self.history.begin_delivery(run, pending, delivery_origin)
        try:
            destination.publish(run.id, run.artifact)
        except Exception as error:
            if on_failure is not None:
                on_failure(pending, error)
            if isinstance(error, RetryablePublication):
                self.history.update(pending, replace(pending, status="retryable_publication"))
            raise
        return self._published(pending)

    def mark_partial(self, run_id: str) -> Run:
        run = self.history.read(run_id)
        if run.artifact is not None and run.status in {"ready", "publishing", "retryable_publication"}:
            partial = replace(run, status="partial_success")
            record = getattr(self.history, "record_partial_success", self.history.update)
            record(run, partial)
            return partial
        return run

    def _published(self, run: Run) -> Run:
        published = replace(run, status="published")
        self.history.update(run, published)
        return published
