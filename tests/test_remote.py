from datetime import UTC, datetime, time
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cadence.remote import run_brief
from cadence.schedule import DailySchedule
from tests.test_notes import PublicationHistory, Storage


class RemoteTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.history = PublicationHistory()
        self.storage = Storage()
        self.schedule = DailySchedule("example-daily", time(0), "Asia/Tokyo", "remote")
        self.now = datetime(2025, 1, 8, 15, 2, tzinfo=UTC)
        self.source = self.root / "2025-01-09.json"
        self.data = json.loads(Path("examples/brief.json").read_text())
        self.data["providers"] = [{"kind": "fake", "model": "first", "authorized": True}]
        self.data["cutoff"] = "2025-01-08T15:00:00Z"
        self.source.write_text(json.dumps(self.data))

    def trigger(self):
        return run_brief(self.schedule, self.root, self.history, self.storage,
                         clock=lambda: self.now)

    def test_remote_job_publishes_for_local_date_and_skips_duplicate(self):
        run = self.trigger()
        self.assertEqual(run.status, "published")
        content = Path(run.artifact).read_bytes()
        self.assertTrue(content.startswith(b"# Technology Brief\n"))
        self.assertEqual(self.storage.objects, {
            "/storage/v1/object/cadence-briefs/daily/2025-01-09.md": content
        })
        self.source.unlink()
        self.assertIsNone(self.trigger())

    def test_stale_export_cannot_be_published_under_a_new_date(self):
        self.data["cutoff"] = "2025-01-08T08:00:00Z"
        self.source.write_text(json.dumps(self.data))
        with self.assertRaisesRegex(ValueError, "cutoff"):
            self.trigger()
        self.assertEqual(self.storage.objects, {})
        self.assertEqual(self.history.read("example-daily:2025-01-08T15:00:00+00:00").status,
                         "generation_failed")

    def test_lost_acknowledgement_preserves_failure_and_stops_duplicate(self):
        original = self.storage.request

        def interrupted(method, path, body=None):
            original(method, path, body)
            raise TimeoutError("private details")

        self.storage.request = interrupted
        with self.assertRaises(TimeoutError):
            self.trigger()
        self.assertEqual(self.history.failures,
                         [("example-daily:2025-01-08T15:00:00+00:00", 1, "TimeoutError")])
        self.assertIsNone(self.trigger())
        self.assertEqual(len(self.storage.objects), 1)

    def test_job_entry_point_runs_once_and_reports_duplicate(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from cadence.remote import main

        output = StringIO()
        with redirect_stdout(output):
            for _ in range(2):
                result = main(["example-daily", str(self.root), "--at", "00:00",
                               "--zone", "Asia/Tokyo"], history=self.history,
                              storage=self.storage, clock=lambda: self.now)
                self.assertEqual(result, 0)
        messages = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([message["status"] for message in messages], ["published", "duplicate"])

    def test_delayed_job_can_target_the_original_day_after_midnight(self):
        from cadence.remote import main

        result = main(["example-daily", str(self.root), "--at", "00:00",
                       "--zone", "Asia/Tokyo", "--day", "2025-01-09"],
                      history=self.history, storage=self.storage,
                      clock=lambda: self.now.replace(day=9))
        self.assertEqual(result, 0)
        self.assertIn("/storage/v1/object/cadence-briefs/daily/2025-01-09.md",
                      self.storage.objects)

    def test_history_failure_is_visible_to_the_job_operator(self):
        from contextlib import redirect_stderr
        from io import StringIO
        from cadence.remote import main

        self.history.available = False
        errors = StringIO()
        with redirect_stderr(errors):
            result = main(["example-daily", str(self.root), "--at", "00:00",
                           "--zone", "Asia/Tokyo"], history=self.history,
                          storage=self.storage, clock=lambda: self.now)
        self.assertEqual(result, 1)
        self.assertIn("history is unavailable", errors.getvalue())

    def test_feed_job_collects_once_after_claim_and_publishes_without_export(self):
        from tests.test_ingest import rss, post
        self.source.unlink()
        config = self.root / "feeds.json"
        url = "https://example.org/feed"
        self.data.pop("listings")
        self.data.pop("cutoff")
        self.data["shared"]["count"] = 1
        self.data["feeds"] = {"Example Engineering": {"url": url}}
        config.write_text(json.dumps(self.data))
        calls = []

        def fetch(source):
            calls.append(source)
            return rss(post())

        def trigger():
            return run_brief(self.schedule, self.root, self.history, self.storage,
                             clock=lambda: self.now, feeds=config, fetch=fetch)

        self.history.available = False
        with self.assertRaises(ConnectionError):
            trigger()
        self.assertEqual(calls, [])
        self.history.available = True
        self.assertEqual(trigger().status, "published")
        self.assertIsNone(trigger())
        self.assertEqual(calls, [url])
        self.assertIn(b"https://example.org/story", next(iter(self.storage.objects.values())))
        self.assertFalse(self.source.exists())

    def test_feed_cli_stops_when_a_publisher_is_unavailable(self):
        from unittest.mock import patch
        from cadence.remote import main
        config = self.root / "feeds.json"
        self.data.pop("listings")
        self.data.pop("cutoff")
        self.data["feeds"] = {"Example Engineering": {"url": "https://example.org/feed"}}
        config.write_text(json.dumps(self.data))
        with patch("cadence.ingest.http.client.HTTPSConnection", side_effect=TimeoutError) as https:
            result = main(["example-daily", str(self.root), "--at", "00:00",
                           "--zone", "Asia/Tokyo", "--feeds", str(config)],
                          history=self.history, storage=self.storage, clock=lambda: self.now)
        self.assertEqual(result, 1)
        self.assertEqual(https.call_count, 1)
        self.assertEqual(self.storage.objects, {})
        self.assertEqual(self.history.read("example-daily:2025-01-08T15:00:00+00:00").status,
                         "generation_failed")

    def test_wrong_workflow_feed_config_is_rejected_before_fetch(self):
        self.data["workflow"]["id"] = "other"
        self.data["feeds"] = {"Example Engineering": {"url": "https://example.org/feed"}}
        self.source.write_text(json.dumps(self.data))
        with self.assertRaisesRegex(ValueError, "workflow"):
            run_brief(self.schedule, self.root, self.history, self.storage,
                      clock=lambda: self.now, feeds=self.source, fetch=self.fail)
