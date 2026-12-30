from datetime import datetime, time
import unittest
from zoneinfo import ZoneInfo

from cadence.n8n.daemon import due_slot


class UnattendedTests(unittest.TestCase):
    def test_child_loads_its_own_credentials_for_the_original_occurrence(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from cadence.n8n.daemon import cli

        now = datetime(2026, 12, 29, 12, tzinfo=ZoneInfo("Asia/Kolkata"))
        instant = "2026-12-29T02:30:00+00:00"
        with TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "connection.json").write_text('{"project":"example"}')
            (home / "installed").write_text("example")
            (home / "deployed").touch()
            (home / "first-day").write_text(now.date().isoformat())
            marker = home / "2026-12-29.started"
            marker.write_text("daily-tech-brief:" + instant)
            with (
                patch("sys.argv", ["daemon", "run-scheduled", instant, "--catch-up"]),
                patch("subprocess.Popen"),
                patch("cadence.n8n.daemon.datetime", wraps=datetime) as clock,
                patch("cadence.n8n.supabase.HOME", home),
                patch("cadence.n8n.supabase.main") as run,
                patch("cadence.n8n.keychain.credentials", return_value=("worker", "key", "publisher")),
            ):
                clock.now.return_value = now
                cli()
                self.assertEqual(run.call_args.args, (None, "worker", "key", "publisher"))
                self.assertEqual(run.call_args.kwargs["scheduled"].id, "daily-tech-brief:" + instant)
                self.assertTrue(run.call_args.kwargs["catch_up"])
                run.reset_mock()
                marker.write_text("different occurrence")
                with self.assertRaisesRegex(SystemExit, "does not match its daily launch marker"):
                    cli()
                run.assert_not_called()

    def test_child_reports_import_failure_without_printing_raw_exception(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest.mock import patch
        from cadence.n8n.daemon import cli

        output = StringIO()
        failure = ImportError("private data", name="cadence.execution")
        args = ["daemon", "run-scheduled", "2026-12-29T02:30:00+00:00"]
        with (
            patch("sys.argv", args),
            patch("cadence.n8n.daemon.run_scheduled", side_effect=failure),
            redirect_stdout(output),
            self.assertRaises(SystemExit) as stopped,
        ):
            cli()
        self.assertEqual(stopped.exception.code, 1)
        self.assertIn("Check that the checkout and virtual environment match", output.getvalue())
        self.assertNotIn("private data", output.getvalue())

    def test_due_dispatch_starts_a_fresh_worker_with_no_credentials_in_arguments(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from cadence.n8n.daemon import serve
        import sys

        now = datetime(2026, 12, 29, 12, tzinfo=ZoneInfo("Asia/Kolkata"))
        with TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "first-day").write_text(now.date().isoformat())
            with (
                patch("cadence.n8n.daemon.ensure_editor"),
                patch("cadence.n8n.daemon.datetime") as clock,
                patch("cadence.n8n.daemon.sleep", side_effect=EOFError),
                patch("cadence.n8n.daemon.subprocess.run") as run_child,
                patch("cadence.n8n.keychain.credentials") as credentials,
                self.assertRaises(EOFError),
            ):
                clock.now.return_value = now
                serve(home, {"project": "example"})
            credentials.assert_not_called()
            run_child.assert_called_once()
            self.assertEqual(run_child.call_args.kwargs["env"]["CADENCE_RESUME_SLOT"],
                             "daily-tech-brief:2026-12-29T02:30:00+00:00")
            self.assertEqual(run_child.call_args.args[0], [
                sys.executable, "-u", "-m", "cadence.n8n.daemon", "run-scheduled",
                "2026-12-29T02:30:00+00:00", "--catch-up",
            ])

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

    def test_saturday_dispatches_both_editions_once_and_sunday_dispatches_daily(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from cadence.editions import WEEKLY
        from cadence.n8n.daemon import dispatch

        saturday = datetime(2027, 1, 2, 8, tzinfo=ZoneInfo("Asia/Kolkata"))
        calls = []
        with TemporaryDirectory() as directory:
            home = Path(directory)
            def execute(slot, catch_up):
                calls.append(slot.id)
            for now in (saturday.replace(hour=7), saturday, saturday, saturday.replace(day=3)):
                dispatch(home, now, saturday.date(), False, execute)
                dispatch(home, now, saturday.date(), False, execute, edition=WEEKLY)
        self.assertEqual(calls, [
            "daily-tech-brief:2027-01-02T02:30:00+00:00",
            "weekly-engineering-reads:2027-01-02T02:30:00+00:00",
            "daily-tech-brief:2027-01-03T02:30:00+00:00",
        ])

    def test_late_saturday_wake_launches_weekly_before_the_next_tick(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from cadence.n8n.daemon import serve

        late = datetime(2027, 1, 2, 23, 59, 55, tzinfo=ZoneInfo("Asia/Kolkata"))
        with TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "first-day").write_text("2027-01-02")
            (home / "weekly-first-day").write_text("2027-01-02")
            (home / "2027-01-02.started").write_text("daily-tech-brief:2027-01-02T02:30:00+00:00")
            with (
                patch("cadence.n8n.daemon.ensure_editor"),
                patch("cadence.n8n.daemon.datetime") as clock,
                patch("cadence.n8n.daemon.sleep", side_effect=EOFError),
                patch("cadence.n8n.daemon.subprocess.run") as child,
                self.assertRaises(EOFError),
            ):
                clock.now.return_value = late
                serve(home, {"project": "example"})
            child.assert_called_once()
            self.assertEqual(child.call_args.args[0][-4:],
                             ["2027-01-02T02:30:00+00:00", "--edition", "weekly", "--catch-up"])

    def test_saturday_service_runs_weekly_once_after_pending_daily_recovery_clears(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from cadence.n8n.daemon import serve

        saturday = datetime(2027, 1, 2, 8, tzinfo=ZoneInfo("Asia/Kolkata"))
        events = []

        def run(command, **options):
            events.append("weekly" if "--edition" in command else "daily")

        def check(home, params, slot, *, final):
            events.append("check " + slot.workflow)
            return events.count("check daily-tech-brief") == 1

        def tick(seconds):
            events.append("sleep")
            if events.count("sleep") == 3:
                raise EOFError
            clock.now.return_value = saturday.replace(minute=events.count("sleep"))

        with TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "first-day").write_text("2027-01-02")
            (home / "weekly-first-day").write_text("2027-01-02")
            with (
                patch("cadence.n8n.daemon.ensure_editor"),
                patch("cadence.n8n.daemon.datetime") as clock,
                patch("cadence.n8n.daemon.sleep", side_effect=tick),
                patch("cadence.n8n.daemon.subprocess.run", side_effect=run),
                patch("cadence.n8n.wake.check_pending", side_effect=check),
                self.assertRaises(EOFError),
            ):
                clock.now.return_value = saturday
                serve(home, {"project": "example"})
        self.assertEqual(events, [
            "daily", "check daily-tech-brief", "sleep",
            "check daily-tech-brief", "weekly", "sleep", "sleep",
        ])
