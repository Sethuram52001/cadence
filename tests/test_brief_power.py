from datetime import datetime
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cadence.n8n.daemon import ZONE, run_scheduled


class BriefPowerTests(unittest.TestCase):
    def setUp(self):
        now = datetime(2026, 12, 30, 8, tzinfo=ZONE)
        home = Path(self.enterContext(TemporaryDirectory()))
        (home / "connection.json").write_text('{"project":"example"}')
        (home / "installed").write_text("example")
        (home / "deployed").touch()
        (home / "first-day").write_text(now.date().isoformat())
        (home / "2026-12-30.started").write_text("daily-tech-brief:2026-12-30T02:30:00+00:00")
        self.enterContext(patch("cadence.n8n.supabase.HOME", home))
        self.enterContext(patch("cadence.n8n.daemon.datetime")).now.return_value = now
        self.enterContext(patch("cadence.n8n.keychain.credentials", return_value=("a", "b", "c")))
        self.worker = self.enterContext(patch("cadence.n8n.supabase.main"))
        self.spawn = self.enterContext(patch("subprocess.Popen"))
        self.enterContext(patch("sys.platform", "darwin"))
        self.scheduled = now

    def test_scheduled_worker_holds_bounded_idle_sleep_assertion_until_it_finishes(self):
        def active(*args, **kwargs):
            self.spawn.assert_called_once_with(
                ["/usr/bin/caffeinate", "-i", "-t", "3600", "-w", str(os.getpid())],
            )
            self.spawn.return_value.terminate.assert_not_called()

        self.worker.side_effect = active
        run_scheduled(self.scheduled, False, False)
        self.worker.assert_called_once()
        self.spawn.return_value.terminate.assert_called_once()
        self.spawn.return_value.wait.assert_called_once()

    def test_unavailable_caffeinate_does_not_cancel_the_brief(self):
        self.spawn.side_effect = FileNotFoundError
        run_scheduled(self.scheduled, False, False)
        self.worker.assert_called_once()

    def test_cleanup_timeout_does_not_mask_worker_exit(self):
        from subprocess import TimeoutExpired

        self.worker.side_effect = SystemExit("Worker stopped")
        assertion = self.spawn.return_value
        assertion.wait.side_effect = [TimeoutExpired("caffeinate", 2), 0]
        with self.assertRaisesRegex(SystemExit, "Worker stopped"):
            run_scheduled(self.scheduled, False, False)
        assertion.terminate.assert_called_once()
        assertion.kill.assert_called_once()

    def test_other_platforms_run_without_caffeinate(self):
        with patch("sys.platform", "linux"):
            run_scheduled(self.scheduled, False, False)
        self.worker.assert_called_once()
        self.spawn.assert_not_called()
