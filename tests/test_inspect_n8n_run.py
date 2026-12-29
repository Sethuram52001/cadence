import io
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock


class InspectRunTests(unittest.TestCase):
    def test_surfaces_old_running_step_without_claiming_it_is_abandoned(self):
        from cadence.n8n.inspect_run import inspect_run

        now = datetime(2026, 12, 28, 3, tzinfo=UTC)
        queue = Mock()
        queue.execute.return_value.fetchall.return_value = [
            ("generate", 1, "running", None, now - timedelta(minutes=20), False, None, None, None),
        ]
        output = io.StringIO()
        self.assertTrue(inspect_run(queue, "daily-2026-12-28", now=now, output=output))
        self.assertIn("may still be active", output.getvalue())
        self.assertIn("daily-2026-12-28", output.getvalue())
        self.assertEqual(queue.execute.call_args.args[1], ("daily-2026-12-28",))

    def test_old_unclaimed_wait_points_to_n8n_and_omits_private_values(self):
        from cadence.n8n.inspect_run import inspect_run

        now = datetime(2026, 12, 28, 3, tzinfo=UTC)
        queue = Mock()
        queue.execute.return_value.fetchall.return_value = [
            ("ingest", 1, "succeeded", False, now - timedelta(minutes=21), True, None, None, None),
            ("generate", 1, "queued", None, now - timedelta(minutes=20), False, None, None, None),
        ]
        output = io.StringIO()
        self.assertTrue(inspect_run(queue, "daily-2026-12-28", now=now, output=output))
        self.assertIn("Callback acknowledgement missing", output.getvalue())
        self.assertIn("already enqueued the next step", output.getvalue())
        self.assertIn("orphaned wait in n8n", output.getvalue())
        self.assertIn("Artifact reference recorded", output.getvalue())

    def test_command_reports_missing_queue_without_starting_work(self):
        import io
        from contextlib import redirect_stdout
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        from cadence.n8n.inspect_run import main

        with TemporaryDirectory() as folder:
            home = Path(folder)
            (home / "connection.json").write_text('{"project": "example"}')
            with (
                patch("cadence.n8n.supabase.HOME", home),
                patch("cadence.n8n.keychain.credentials", return_value=("worker", "", "")),
                patch("cadence.n8n.supabase.open_worker_db") as connect,
                redirect_stdout(io.StringIO()) as output,
            ):
                queue = connect.return_value.__enter__.return_value
                queue.execute.return_value.fetchall.return_value = []
                self.assertEqual(main(["daily-2026-12-28"]), 1)
                self.assertIn("No queue entries", output.getvalue())
                self.assertEqual(queue.execute.call_count, 1)

    def test_saved_terminal_result_without_acknowledgement_requires_review(self):
        from cadence.n8n.inspect_run import inspect_run

        now = datetime(2026, 12, 28, 3, tzinfo=UTC)
        queue = Mock()
        queue.execute.return_value.fetchall.return_value = [
            ("generate", 1, "succeeded", None, now - timedelta(minutes=3), True, None, None, None),
        ]
        output = io.StringIO()
        inspect_run(queue, "daily-2026-12-28", now=now, output=output)
        self.assertIn("Callback acknowledgement missing", output.getvalue())
        self.assertIn("Review before attempting recovery", output.getvalue())

    def test_reports_child_execution_and_delivery_without_showing_callback(self):
        from cadence.n8n.inspect_run import inspect_run

        now = datetime(2026, 12, 28, 3, tzinfo=UTC)
        queue = Mock()
        signature = "a" * 64
        callback = f"http://127.0.0.1:15680/webhook-waiting/42/attempt-1?signature={signature}"
        queue.execute.return_value.fetchall.return_value = [
            ("publish", 1, "succeeded", True, now, True, callback,
             "daily-brief:2026-12-28T02:30:00+00:00", "published"),
        ]
        output = io.StringIO()
        self.assertTrue(inspect_run(queue, "daily-2026-12-28", now=now, output=output))
        self.assertIn("n8n child execution 42", output.getvalue())
        self.assertIn("daily-brief:2026-12-28T02:30:00+00:00", output.getvalue())
        self.assertIn("published", output.getvalue())
        self.assertNotIn(signature, output.getvalue())

    def test_recent_running_step_is_reported_without_orphan_warning(self):
        from cadence.n8n.inspect_run import inspect_run

        now = datetime(2026, 12, 28, 3, tzinfo=UTC)
        queue = Mock()
        queue.execute.return_value.fetchall.return_value = [
            ("generate", 1, "running", None, now - timedelta(minutes=9),
             False, None, None, None),
        ]
        output = io.StringIO()
        inspect_run(queue, "daily-2026-12-28", now=now, output=output)
        self.assertIn("generate attempt 1: running", output.getvalue())
        self.assertNotIn("Past the workflow wait window", output.getvalue())
        self.assertNotIn("orphaned", output.getvalue())

    def test_extended_generation_wait_does_not_flag_an_active_local_fallback(self):
        from cadence.n8n.inspect_run import inspect_run

        now = datetime(2026, 12, 28, 3, tzinfo=UTC)
        queue = Mock()
        queue.execute.return_value.fetchall.return_value = [
            ("generate", 1, "running", None, now - timedelta(minutes=20),
             False, None, None, None),
        ]
        output = io.StringIO()
        inspect_run(queue, "daily-2026-12-28", now=now, output=output, extended_generation=True)
        self.assertNotIn("Past the workflow wait window", output.getvalue())

    def test_shows_partial_success_and_persisted_delivery_attempt_origins(self):
        from cadence.n8n.inspect_run import inspect_run

        now = datetime(2026, 12, 28, 3, tzinfo=UTC)
        occurrence = "daily-brief:2026-12-28T02:30:00+00:00"
        queue = Mock()
        queue.execute.return_value.fetchone.return_value = (True,)
        queue.execute.return_value.fetchall.side_effect = [
            [
                ("generate", 1, "succeeded", True, now, True, None, occurrence, "partial_success"),
                ("publish", 1, "transient", False, now, False, None, None, None),
                ("publish", 2, "failed", True, now, False, None, None, None),
            ],
            [
                (occurrence, 1, "initial", "RetryablePublication"),
                (occurrence, 2, "automatic", "UncertainDelivery"),
                (occurrence, 2, None, None),
                (occurrence, 3, "manual", None),
            ],
        ]
        output = io.StringIO()
        inspect_run(queue, "daily-2026-12-28", now=now, output=output)
        report = output.getvalue()
        self.assertIn(f"Cadence occurrence {occurrence}: Partial Success.", report)
        self.assertIn("n8n already enqueued publish attempt 2", report)
        self.assertIn("Delivery attempt 1 (initial): RetryablePublication", report)
        self.assertIn("Delivery attempt 2 (automatic): UncertainDelivery", report)
        self.assertIn("Previously recorded Partial Success after 2 delivery attempts", report)
        self.assertIn("Delivery attempt 3 (manual): no failure recorded", report)
