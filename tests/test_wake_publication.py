"""Exercise a delayed n8n successor through the scheduled service with offline providers."""
from contextlib import nullcontext
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, Mock, patch

from cadence.artifacts import brief_artifact_path
from cadence.execution import Run
from cadence.n8n.daemon import serve, ZONE
from cadence.n8n.drafts import save_receipt
from tests.test_n8n_recovery import BRIEF, History, OCCURRENCE, PATH, REQUEST, Storage


class WakeTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        self.now = OCCURRENCE.scheduled_at.astimezone(ZONE) + timedelta(minutes=2)
        (self.home / "first-day").write_text(str(self.now.date()))
        (self.home / f"{self.now.date()}.started").write_text(OCCURRENCE.id)
        work = self.home / "results" / REQUEST
        draft = brief_artifact_path(work, OCCURRENCE.id)
        draft.parent.mkdir(parents=True)
        draft.write_bytes(BRIEF)
        save_receipt(draft)
        self.pending = work / ".publish-pending"
        self.pending.write_text(OCCURRENCE.id)
        self.history = History(Run(OCCURRENCE.id, OCCURRENCE.scheduled_at, self.now,
                                   str(draft), "partial_success", 0))
        self.storage = Storage()
        self.queue = MagicMock()
        self.queue.execute.side_effect = self.execute
        self.steps = [("generate", 1, "live", "succeeded", str(draft))]
        self.publish = ("publish", 1, "live", "queued", None)
        self.claim = (REQUEST, "publish", 1, "live", "callback", str(draft))
        self.finished = []
        self.alert = Mock()

    def execute(self, sql, params):
        result = Mock()
        if "SELECT DISTINCT run_id" in sql:
            result.fetchall.return_value = [(REQUEST,)]
        elif "FROM cadence.steps" in sql:
            self.assertEqual(params, (REQUEST,))
            result.fetchall.return_value = list(self.steps)
        elif "claim_step" in sql:
            self.assertEqual(params, (REQUEST,))
            result.fetchone.return_value = self.claim
        elif "finish_step" in sql:
            self.finished.append(params)
        elif "notify_step" not in sql:
            self.fail(sql)
        return result

    def run_service(self, *, never_queued=False):
        ticks = 0

        def tick(_):
            nonlocal ticks
            if never_queued:
                ticks += 1
                if ticks > 40:
                    raise EOFError
                clock.now.return_value += timedelta(minutes=1)
                return
            if self.publish in self.steps:
                raise EOFError
            self.steps.append(self.publish)
            clock.now.return_value += timedelta(minutes=31)

        with (
            patch("cadence.n8n.daemon.datetime", wraps=datetime) as clock,
            patch("cadence.n8n.daemon.ensure_editor"),
            patch("cadence.n8n.daemon.sleep", side_effect=tick),
            patch("cadence.n8n.keychain.credentials", return_value=("worker", "key", "publisher")),
            patch("cadence.n8n.supabase.open_worker_db", return_value=nullcontext(self.queue)),
            patch("cadence.n8n.supabase.worker_dsn", return_value="offline"),
            patch("cadence.n8n.supabase.publication_history_available", return_value=True),
            patch("cadence.n8n.supabase.publisher_storage", return_value=nullcontext(self.storage)),
            patch("cadence.postgres_history.PostgresHistory", return_value=self.history),
            patch("cadence.n8n.worker.notify", return_value=True),
            patch("cadence.n8n.notifications.local_reporter", return_value=self.alert),
            patch("subprocess.Popen"),
            patch("subprocess.run") as dispatch,
            self.assertRaises(EOFError),
        ):
            clock.now.return_value = self.now
            serve(self.home, {"project": "example"})
        dispatch.assert_not_called()

    def test_wake_after_generation_wait_finishes_only_original_publish(self):
        self.run_service()
        self.assertEqual(self.storage.uploads, [(PATH, BRIEF)])
        self.assertEqual(self.history.run.status, "published")
        self.assertEqual(self.finished, [(REQUEST, "publish", 1, "succeeded", self.history.run.artifact)])
        self.assertFalse(self.pending.exists())
        self.run_service()
        self.assertEqual(len(self.storage.uploads), 1)
        self.alert.assert_not_called()

    def test_an_unexpected_claim_stops_without_publishing_or_completing_it(self):
        self.claim = (REQUEST, "publish", 2, "live", "callback", self.history.run.artifact)
        self.run_service()
        self.assertFalse(self.finished)
        self.assertFalse(self.storage.uploads)
        self.alert.assert_called_once()

    def test_an_already_running_publish_is_left_for_review(self):
        self.publish = ("publish", 1, "live", "running", None)
        self.run_service()
        self.assertFalse(self.storage.uploads)
        self.assertFalse(self.finished)
        self.alert.assert_called_once()

    def test_no_successor_stops_after_the_bounded_wait(self):
        self.run_service(never_queued=True)
        self.assertFalse(self.storage.uploads)
        self.assertFalse(self.pending.exists())
        self.alert.assert_called_once()

    def test_stale_launch_marker_cannot_authorize_publication(self):
        (self.home / f"{self.now.date()}.started").write_text("another occurrence")
        self.run_service()
        self.assertFalse(self.storage.uploads)
        self.queue.execute.assert_not_called()
