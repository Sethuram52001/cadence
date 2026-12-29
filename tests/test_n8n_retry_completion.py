from contextlib import nullcontext, redirect_stdout
from datetime import UTC, datetime, timedelta
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

from cadence.execution import Occurrence
from cadence.n8n.notifications import FailureEvent, Outcome
from cadence.n8n.worker import PORT, run

from tests.support import reply, sample
from tests.test_execution import History


class RetryCompletionTests(unittest.TestCase):
    def test_expired_unclaimed_ingest_retries_original_occurrence_once(self):
        self.run_replacement()

    def test_terminal_generation_failure_alerts_for_the_original_occurrence(self):
        self.run_replacement(fail_generation=True)

    def test_authorized_fallback_publishes_once_without_an_alert(self):
        self.run_replacement(use_fallback=True)

    def test_local_fallback_has_more_than_twenty_minutes_of_generation_budget(self):
        self.run_replacement(use_fallback=True, local_fallback=True)

    def test_uncertain_publication_alerts_without_repeating_the_upload(self):
        self.run_replacement(fail_publication=True)

    def run_replacement(self, *, fail_generation=False, use_fallback=False,
                        local_fallback=False, fail_publication=False):
        scheduled_at = datetime(2026, 12, 29, 2, 30, tzinfo=UTC)
        now = scheduled_at + timedelta(minutes=30)
        slot = Occurrence("daily-tech-brief", scheduled_at)
        original_request = "daily-2026-12-29"
        callback = f"http://127.0.0.1:{PORT}/webhook-waiting/17/attempt-1?signature=" + "a" * 64
        pending_ingest = ("ingest", 1, "live", "queued", callback, None, None, scheduled_at)
        original_reads = []
        triggered = []
        claimed = []
        completed = []
        uploads = []
        model_urls = []
        models = []
        notified = []
        writes = []
        alerts = []
        prior_artifact = None

        def trigger(request_id):
            triggered.append(request_id)

        def execute(sql, params):
            nonlocal prior_artifact
            result = Mock()
            if "SELECT step, attempt, scenario, status, callback" in sql:
                original_reads.append(params)
                result.fetchall.return_value = [pending_ingest]
                return result
            if "cadence.claim_step" in sql:
                claimed.append(params[0])
                step = next(steps)
                new_callback = callback.replace("/17/", "/18/")
                result.fetchone.return_value = (params[0], step, 1, "live", new_callback, prior_artifact)
            elif "cadence.finish_step" in sql:
                completed.append(params[:4])
                prior_artifact = params[4]
                writes.append(params[0])
            elif "cadence.notify_step" in sql:
                writes.append(params[0])
            else:
                self.fail(f"Unexpected queue operation: {sql}")
            return result

        date_path = "cadence-briefs/daily/2026-12-29.md"

        def request(method, path, body=None):
            if method == "GET":
                if path == f"/storage/v1/object/authenticated/{date_path}" and uploads:
                    return 200, uploads[0][1]
                return 404, b'{"code":"NoSuchKey"}'
            self.assertEqual((method, path), ("POST", f"/storage/v1/object/{date_path}"))
            uploads.append((path, body))
            if fail_publication:
                raise TimeoutError("Lost Storage acknowledgement")
            return 200, b""

        export = sample(n=2)
        export["workflow"]["id"] = slot.workflow
        export["shared"]["count"] = 1
        export["cutoff"] = scheduled_at.isoformat()
        for article in export["listings"][0]["pages"][0]["articles"]:
            article["published"] = (scheduled_at - timedelta(hours=2)).isoformat()
        # A post published after the original due time is excluded even though it
        # arrived before the fresh request.
        export["listings"][0]["pages"][0]["articles"][1]["published"] = (
            scheduled_at + timedelta(minutes=5)
        ).isoformat()

        def generate(provider, inputs, audit):
            if fail_generation:
                raise ValueError("private response must not be included in the alert")
            models.append(provider["model"])
            if use_fallback and provider["model"] == "gpt-6-luna":
                self.assertLessEqual(audit.timeout(600), 240)
                raise TimeoutError
            if local_fallback:
                self.assertEqual(audit.timeout(1200), 1200)
            audit.check(json.dumps(inputs))
            audit.confirm_model(provider["model"])
            model_urls.extend(article["url"] for article in inputs["articles"])
            return json.dumps(reply(inputs))

        def collect_feed(config, cutoff):
            return dict(export, providers=config["providers"],
                        fallback_provider=config.get("fallback_provider"))

        def notify(base, url, payload):
            notified.append((url, payload["run_id"]))
            return True

        steps = iter(("ingest", "generate", "publish"))
        queue = Mock()
        queue.execute.side_effect = execute
        clock = Mock(wraps=datetime)
        clock.now.return_value = now
        history = Mock(wraps=History())
        history.publication_lock = Mock(return_value=nullcontext())
        history.record_publication_failure = Mock()
        storage = Mock()
        storage.request.side_effect = request
        child_terminated = Mock(return_value=True)
        with TemporaryDirectory() as folder:
            home = Path(folder)
            (home / "auth.json").touch()
            config = home / "feeds.json"
            settings = {"workflow": {"id": slot.workflow}}
            if use_fallback:
                settings["fallback_provider"] = {
                    "kind": "ollama" if local_fallback else "codex",
                    "model": "backup", "authorized": True,
                }
            config.write_text(json.dumps(settings))
            with (
                patch.dict("os.environ", {"CADENCE_CODEX_HOME": str(home)}),
                patch("cadence.n8n.worker.shutil.which", return_value="/fake/codex"),
                patch("cadence.n8n.worker.datetime", clock),
                patch("cadence.n8n.worker._trigger", side_effect=trigger),
                patch("cadence.n8n.worker.collect", side_effect=collect_feed) as collect,
                patch("cadence.n8n.worker.notify", side_effect=notify),
                patch("cadence.cli.PROVIDERS", {"codex": generate, "ollama": generate}),
                patch("subprocess.check_output", side_effect=OSError("unavailable")),
                patch("cadence.postgres_history.PostgresHistory", return_value=history),
                patch("psycopg.connect", side_effect=lambda *args, **kwargs: nullcontext(queue)),
                redirect_stdout(StringIO()),
            ):
                if fail_generation:
                    with self.assertRaisesRegex(RuntimeError, "Check n8n and history"):
                        run(config, home / "work", "fake", storage, scheduled=slot,
                            child_terminated=child_terminated, report_alert=alerts.append)
                    self.assertEqual(alerts, [
                        FailureEvent(slot.workflow, slot.id, "generate", Outcome.INTERVENTION_REQUIRED)
                    ])
                    self.assertFalse(uploads)
                    self.assertEqual(history.read(slot.id).status, "generation_failed")
                    return
                if fail_publication:
                    with self.assertRaisesRegex(RuntimeError, "Check n8n and history"):
                        run(config, home / "work", "fake", storage, scheduled=slot,
                            child_terminated=child_terminated, report_alert=alerts.append)
                    self.assertEqual(alerts, [
                        FailureEvent(slot.workflow, slot.id, "publish", Outcome.DELIVERY_UNCERTAIN)
                    ])
                    self.assertEqual(len(uploads), 1)
                    self.assertEqual(history.read(slot.id).delivery_attempts, 1)
                    return
                draft = run(config, home / "work", "fake", storage, scheduled=slot,
                            child_terminated=child_terminated, report_alert=alerts.append,
                            extended_generation=local_fallback)
                self.assertFalse(alerts)
            if use_fallback:
                self.assertEqual(models, ["gpt-6-luna", "backup"])
                attempts = json.loads(draft.with_suffix(".models.json").read_text())
                self.assertEqual([(a["role"], a["model"], a["succeeded"]) for a in attempts],
                                 [("primary", "gpt-6-luna", False), ("fallback", "backup", True)])
            self.assertEqual(len(uploads), 1)
            self.assertEqual(uploads[0][1], draft.read_bytes())
            self.assertEqual(history.read(slot.id).artifact, str(draft))
            self.assertEqual(collect.call_args.args[1], scheduled_at)

        child_terminated.assert_called_once_with("17")
        self.assertEqual(original_reads, [(original_request,)])
        fresh_request, = triggered
        self.assertEqual(UUID(fresh_request).version, 4)
        self.assertNotEqual(fresh_request, original_request)
        self.assertEqual(claimed, [fresh_request] * 3)
        self.assertEqual(writes, [fresh_request] * 6)
        self.assertEqual(completed, [
            (fresh_request, step, 1, "succeeded") for step in ("ingest", "generate", "publish")
        ])
        finished = history.read(slot.id)
        self.assertEqual((finished.scheduled_at, finished.started_at), (scheduled_at, now))
        self.assertEqual((finished.status, finished.delivery_attempts), ("published", 1))
        self.assertEqual(notified, [(callback.replace("/17/", "/18/"), fresh_request)] * 3)
        self.assertEqual(model_urls, ["https://example.org/story/0"])
