import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

from cadence.n8n.worker import PORT

FEED_CONFIG = (
    '{"workflow":{"id":"daily-tech-brief"},'
    '"providers":[{"kind":"codex","model":"gpt-6-luna","authorized":true}]}'
)

NOW = datetime(2026, 12, 29, 3, tzinfo=UTC)
CALLBACK = f"http://127.0.0.1:{PORT}/webhook-waiting/17/attempt-1?signature=" + "a" * 64


class ExpiredIngestTests(unittest.TestCase):
    def test_sole_old_queued_ingest_and_terminal_child_can_be_replaced(self):
        from cadence.n8n.retry_unclaimed import verify_expired_ingest

        queue = Mock()
        queue.execute.return_value.fetchall.return_value = [
            ("ingest", 1, "live", "queued", CALLBACK, None, None, NOW - timedelta(minutes=20))
        ]
        terminal = Mock(return_value=True)
        verify_expired_ingest(queue, "daily-2026-12-29", terminal, now=NOW)
        terminal.assert_called_once_with("17")

    def test_age_alone_or_claimed_ingest_never_authorizes_recovery(self):
        from cadence.n8n.retry_unclaimed import verify_expired_ingest

        for status, age, terminal, expected in (
            ("queued", 11, False, "not confirmed stopped"),
            ("queued", 5, True, "not passed"),
            ("running", 20, True, "already advanced"),
        ):
            with self.subTest(status=status, age=age, terminal=terminal):
                queue = Mock()
                queue.execute.return_value.fetchall.return_value = [
                    ("ingest", 1, "live", status, CALLBACK, None, None, NOW - timedelta(minutes=age))
                ]
                with self.assertRaisesRegex(RuntimeError, expected):
                    verify_expired_ingest(queue, "daily-2026-12-29", lambda _: terminal, now=NOW)


class WorkerRetryTests(unittest.TestCase):
    def test_explicit_recovery_records_a_fresh_request_before_triggering(self):
        import os
        import sys
        from contextlib import nullcontext
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import patch
        from uuid import UUID

        from cadence.execution import Occurrence
        from cadence.n8n.worker import run

        with TemporaryDirectory() as folder:
            home = Path(folder)
            (home / "auth.json").touch()
            config = home / "feeds.json"
            config.write_text(FEED_CONFIG)
            work = home / "work"
            slot = Occurrence("daily-tech-brief", NOW - timedelta(minutes=30))
            history = Mock()
            history.read.side_effect = KeyError
            storage = Mock()
            storage.request.return_value = (404, b'{"code":"NoSuchKey"}')
            queue = Mock()
            queue.execute.return_value.fetchall.return_value = [
                ("ingest", 1, "live", "queued", CALLBACK, None, None, NOW - timedelta(minutes=20))
            ]
            clock = Mock(wraps=datetime)
            clock.now.return_value = NOW

            def check_request(request_id):
                self.assertEqual(UUID(request_id).version, 4)
                self.assertEqual((work / ".retry-2026-12-29").read_text().strip(), request_id)
                raise TimeoutError("Simulated lost webhook reply")

            with (
                patch.dict(os.environ, {"CADENCE_CODEX_HOME": str(home)}),
                patch("cadence.n8n.worker.shutil.which", return_value="/fake/codex"),
                patch("cadence.n8n.worker.datetime", clock),
                patch("cadence.n8n.worker._trigger", side_effect=check_request) as trigger,
                patch.dict(sys.modules, {
                    "cadence.postgres_history": SimpleNamespace(PostgresHistory=Mock(return_value=history)),
                    "psycopg": SimpleNamespace(connect=Mock(return_value=nullcontext(queue))),
                }),
            ):
                with self.assertRaisesRegex(TimeoutError, "lost webhook reply"):
                    run(config, work, "fake", storage, scheduled=slot, child_terminated=lambda _: True)
                replacement = trigger.call_args.args[0]
                self.assertNotEqual(replacement, "daily-2026-12-29")
                history.read.assert_called_once_with(slot.id)
                storage.request.assert_called_once_with(
                    "GET", "/storage/v1/object/authenticated/cadence-briefs/daily/2026-12-29.md"
                )

                queue.execute.return_value.fetchall.return_value = []
                with self.assertRaisesRegex(RuntimeError, "only one unclaimed ingest"):
                    run(config, work, "fake", storage, scheduled=slot, child_terminated=lambda _: True)
                self.assertEqual(queue.execute.call_args.args[1], (replacement,))
                with self.assertRaisesRegex(RuntimeError, "explicit recovery request exists"):
                    run(config, work, "fake", storage, scheduled=slot, catch_up=True)

            history.claim.assert_not_called()
            trigger.assert_called_once_with(replacement)

    def test_retry_while_normal_worker_holds_lock_stops_before_preflight(self):
        import fcntl
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from cadence.n8n.worker import run

        with TemporaryDirectory() as folder:
            work = Path(folder)
            storage = Mock()
            with (work / ".worker.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                with self.assertRaisesRegex(RuntimeError, "Another Cadence worker is active"):
                    run(work / "feeds.json", work, "fake", storage,
                        child_terminated=lambda _: self.fail("Should not look up execution"))
            storage.request.assert_not_called()

    def test_normal_catch_up_never_claims_an_ingest_past_wait_limit(self):
        import os
        import sys
        from contextlib import nullcontext
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import patch

        from cadence.execution import Occurrence
        from cadence.n8n.worker import run

        for age in (11, 1):
            with self.subTest(age=age), TemporaryDirectory() as folder:
                home = Path(folder)
                (home / "auth.json").touch()
                config = home / "feeds.json"
                config.write_text(FEED_CONFIG)
                slot = Occurrence("daily-tech-brief", NOW - timedelta(minutes=30))
                history = Mock()
                history.read.side_effect = KeyError
                storage = Mock()
                storage.request.return_value = (404, b'{"code":"NoSuchKey"}')
                queue = Mock()
                queue.execute.return_value.fetchone.return_value = ("queued", NOW - timedelta(minutes=age))
                clock = Mock(wraps=datetime)
                clock.now.return_value = NOW
                expected = "past the n8n wait window" if age == 11 else "fresh ingest reached claim"

                with (
                    patch.dict(os.environ, {"CADENCE_CODEX_HOME": str(home)}),
                    patch("cadence.n8n.worker.shutil.which", return_value="/fake/codex"),
                    patch("cadence.n8n.worker.datetime", clock),
                    patch("cadence.n8n.worker._trigger") as trigger,
                    patch("cadence.n8n.worker._claim", side_effect=RuntimeError("fresh ingest reached claim")) as claim,
                    patch.dict(sys.modules, {
                        "cadence.postgres_history": SimpleNamespace(PostgresHistory=Mock(return_value=history)),
                        "psycopg": SimpleNamespace(connect=Mock(return_value=nullcontext(queue))),
                    }),
                    self.assertRaisesRegex(RuntimeError, expected),
                ):
                    run(config, home / "work", "fake", storage, scheduled=slot, catch_up=True)
                trigger.assert_not_called()
                if age == 11:
                    claim.assert_not_called()
                else:
                    claim.assert_called_once_with(queue, "daily-2026-12-29")
