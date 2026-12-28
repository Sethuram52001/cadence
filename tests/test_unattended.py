from datetime import datetime, time
import unittest
from zoneinfo import ZoneInfo

from cadence.n8n.daemon import due_slot


class UnattendedTests(unittest.TestCase):
    def test_first_start_and_wake(self):
        zone = ZoneInfo("Asia/Kolkata")
        before = datetime(2026, 12, 29, 7, 59, tzinfo=zone)
        awake = before.replace(hour=12)
        self.assertIsNone(due_slot(before, time(8), before.date()))
        self.assertIsNone(due_slot(awake, time(8), awake.replace(day=30).date()))
        slot = due_slot(awake, time(8), before.date())
        self.assertEqual(slot.id, "daily-tech-brief:2026-12-29T02:30:00+00:00")

    def test_admission_once_even_after_restart_or_failure(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from cadence.n8n.daemon import dispatch
        calls = []
        now = datetime(2026, 12, 29, 12, tzinfo=ZoneInfo("Asia/Kolkata"))
        with TemporaryDirectory() as directory:
            home = Path(directory)
            def failed(slot, catch_up):
                calls.append((slot.id, catch_up))
                raise ConnectionError
            with self.assertRaises(ConnectionError):
                dispatch(home, now, now.date(), True, failed)
            dispatch(home, now, now.date(), True, failed)
        self.assertEqual(calls, [("daily-tech-brief:2026-12-29T02:30:00+00:00", True)])

    def test_credentials_checked_before_storage(self):
        from unittest.mock import Mock
        from cadence.n8n.daemon import configure
        save = Mock()
        verify = Mock(side_effect=ConnectionError)
        with self.assertRaises(ConnectionError):
            configure("example", ["worker", "key", "publisher"], verify, save)
        save.assert_not_called()

    def test_launch_agent_runs_worker_only(self):
        from pathlib import Path
        from cadence.n8n.daemon import launch_config
        config = launch_config(Path("/root"), Path("/private"), "/venv/python", "/bin")
        self.assertEqual(config["ProgramArguments"], ["/venv/python", "-u", "-m", "cadence.n8n.daemon", "serve"])
        self.assertEqual(set(config["EnvironmentVariables"]), {"PATH", "CADENCE_CODEX_HOME"})
        self.assertTrue(config["RunAtLoad"])

    def test_previous_briefs_exclude_story_even_with_tracking_changes(self):
        from unittest.mock import Mock
        from cadence.n8n.worker import previous_stories
        from hashlib import sha256
        storage = Mock()
        storage.request.side_effect = [
            (200, b"### [Item](<https://example.org/post?utm_source=feed>)\n"),
            (400, b'{"code":"NoSuchKey"}'),
        ]
        today = datetime(2026, 12, 29).date()
        self.assertEqual(previous_stories(storage, today),
                         {sha256(b"https://example.org/post").hexdigest()})
        self.assertTrue(storage.request.call_args.args[1].endswith("/2026-12-27.md"))
        storage.request.side_effect = [(403, b"")]
        with self.assertRaises(RuntimeError):
            previous_stories(storage, today)
