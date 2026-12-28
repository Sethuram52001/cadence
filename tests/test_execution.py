from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cadence.execution import ExecutionEngine, HistoryUnavailable, Occurrence


class History:
    def __init__(self):
        self.runs = {}
        self.available = True

    def check(self):
        if not self.available:
            raise HistoryUnavailable("History unavailable")

    def claim(self, run):
        self.check()
        if run.id in self.runs:
            return False
        self.runs[run.id] = run
        return True

    def read(self, run_id):
        self.check()
        return self.runs[run_id]

    def update(self, previous, run):
        if self.read(run.id) != previous:
            raise RuntimeError("Run changed")
        self.runs[run.id] = run


class ExecutionTest(unittest.TestCase):
    def setUp(self):
        self.history = History()
        self.due = datetime(2026, 12, 20, 8, tzinfo=timezone.utc)
        self.now = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
        self.occurrence = Occurrence("daily", self.due)
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.artifact = Path(workspace.name) / "brief.md"
        self.generated = 0

    def produce(self, run_id):
        self.generated += 1
        self.artifact.write_text("# Example brief\n", encoding="utf-8")
        return str(self.artifact)

    def engine(self):
        return ExecutionEngine(self.history, self.produce, clock=lambda: self.now)

    def test_wake_claims_one_due_occurrence_and_records_both_times(self):
        self.now = self.due.replace(hour=7)
        self.assertIsNone(self.engine().accept_local(self.occurrence))
        self.assertEqual(self.generated, 0)
        self.now = self.due.replace(hour=12)
        run = self.engine().accept_local(self.occurrence)
        self.assertEqual(run.scheduled_at, self.due)
        self.assertEqual(run.started_at, self.now)
        self.assertEqual(self.history.read(run.id).artifact, str(self.artifact))
        self.assertIsNone(self.engine().accept_local(self.occurrence))
        self.assertEqual(self.generated, 1)

    def test_unavailable_history_blocks_all_work_until_explicit_request(self):
        self.history.available = False
        with self.assertRaisesRegex(ConnectionError, "History unavailable"):
            self.engine().accept_local(self.occurrence)
        self.history.available = True
        self.assertEqual(self.generated, 0)
        self.assertEqual(self.history.runs, {})
        self.assertIsNotNone(self.engine().accept_local(self.occurrence))

    def test_restart_reconciles_interrupted_handoff_without_publishing_twice(self):
        accepted = {}

        class Destination:
            def lookup(self, key):
                return "published" if key in accepted else "missing"

            def publish(self, key, artifact):
                if key in accepted:
                    raise AssertionError("Duplicate publication")
                accepted[key] = Path(artifact).read_text(encoding="utf-8")
                raise InterruptedError("Worker interrupted after acceptance")

        destination = Destination()
        run = self.engine().accept_local(self.occurrence)
        with self.assertRaises(InterruptedError):
            self.engine().deliver(run.id, destination)
        finished = self.engine().deliver(run.id, destination)
        self.assertEqual(finished.status, "published")
        self.assertEqual(accepted, {run.id: "# Example brief\n"})
        self.assertEqual(self.generated, 1)

    def test_restart_stops_when_previous_handoff_cannot_be_verified(self):
        from cadence.execution import UncertainDelivery

        class Destination:
            calls = 0

            def lookup(self, key):
                return "unknown"

            def publish(self, key, artifact):
                self.calls += 1
                raise InterruptedError("Lost acknowledgment")

        destination = Destination()
        run = self.engine().accept_local(self.occurrence)
        with self.assertRaises(InterruptedError):
            self.engine().deliver(run.id, destination)
        with self.assertRaises(UncertainDelivery):
            self.engine().deliver(run.id, destination)
        self.assertEqual(destination.calls, 1)
        self.assertEqual(self.generated, 1)

    def test_restart_retries_missing_publication_using_the_saved_file(self):
        published = []

        class Destination:
            calls = 0

            def lookup(self, key):
                return "missing"

            def publish(self, key, artifact):
                self.calls += 1
                if self.calls == 1:
                    raise InterruptedError("Worker interrupted before acceptance")
                published.append((key, Path(artifact).read_text(encoding="utf-8")))

        destination = Destination()
        run = self.engine().accept_local(self.occurrence)
        with self.assertRaises(InterruptedError):
            self.engine().deliver(run.id, destination)
        finished = self.engine().deliver(run.id, destination)
        self.assertEqual(finished.delivery_attempts, 2)
        self.assertEqual(finished.status, "published")
        self.assertEqual(published, [(run.id, "# Example brief\n")])
        self.assertEqual(self.generated, 1)
