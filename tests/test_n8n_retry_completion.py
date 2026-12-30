from contextlib import nullcontext, redirect_stdout
from datetime import UTC, datetime, timedelta
from enum import Enum, auto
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

from tests.support import reply, sample, weekly_reply
from tests.test_execution import History


class Launch(Enum):
    REPLACEMENT = auto()
    DAILY = auto()
    WEEKLY = auto()


class RetryCompletionTests(unittest.TestCase):
    def test_expired_unclaimed_ingest_retries_original_occurrence_once(self):
        self.run_brief()

    def test_weekly_worker_starts_its_own_parent_and_publishes_a_separate_edition(self):
        self.run_brief(launch=Launch.WEEKLY)

    def test_weekly_local_provider_runs_without_codex_login(self):
        self.run_brief(launch=Launch.WEEKLY, primary={"kind": "ollama", "model": "local", "authorized": True})

    def test_scheduled_worker_requires_explicit_provider_permission_before_starting(self):
        with TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "auth.json").touch()
            config = home / "feeds.json"
            storage = Mock()
            with (
                patch.dict("os.environ", {"CADENCE_CODEX_HOME": str(home)}),
                patch("cadence.n8n.worker.shutil.which", return_value="/fake/codex"),
                patch("cadence.n8n.worker.datetime", wraps=datetime) as clock,
                patch("cadence.postgres_history.PostgresHistory") as history,
            ):
                clock.now.return_value = datetime(2026, 12, 26, 3, tzinfo=UTC)
                for workflow in ("weekly-engineering-reads", "daily-tech-brief"):
                    slot = Occurrence(workflow, datetime(2026, 12, 26, 2, 30, tzinfo=UTC))
                    for providers in ([], [{"kind": "codex", "model": "private", "authorized": False}]):
                        with self.subTest(workflow=workflow, providers=providers):
                            config.write_text(json.dumps({"workflow": {"id": workflow}, "providers": providers}))
                            with self.assertRaisesRegex(ValueError, "provider|permission"):
                                run(config, home / "work", "fake", storage, scheduled=slot)
                history.assert_not_called()
                storage.request.assert_not_called()

    def test_terminal_generation_failure_alerts_for_the_original_occurrence(self):
        self.run_brief(fail_generation=True)

    def test_authorized_fallback_publishes_once_without_an_alert(self):
        self.run_brief(use_fallback=True)

    def test_local_fallback_has_more_than_twenty_minutes_of_generation_budget(self):
        self.run_brief(use_fallback=True, local_fallback=True)

    def test_uncertain_publication_alerts_without_repeating_the_upload(self):
        self.run_brief(fail_publication=True)

    def test_transient_feed_failure_retries_ingest_before_generation(self):
        self.run_brief(ingest_failures=1)

    def test_transient_ingest_exhaustion_alerts_once_without_generation(self):
        self.run_brief(ingest_failures=3)

    def test_rejected_publication_retries_only_the_saved_brief(self):
        self.run_brief(publication_rejections=1)

    def test_publication_exhaustion_records_partial_success_and_alerts_once(self):
        self.run_brief(publication_rejections=3)

    def test_pre_migration_publication_keeps_legacy_state_and_does_not_retry(self):
        self.run_brief(publication_rejections=1, publication_history_enabled=False)

    def test_saved_brief_is_partial_success_when_generation_callback_cannot_be_confirmed(self):
        self.run_brief(lose_generation_callback=True)

    def test_interrupted_daily_handoff_leaves_a_publication_only_marker(self):
        self.run_brief(lose_generation_callback=True, launch=Launch.DAILY)

    def test_older_scheduler_still_alerts_when_it_cannot_monitor_the_handoff(self):
        self.run_brief(lose_generation_callback=True, launch=Launch.DAILY, supervised=False)

    def run_brief(self, *, launch=Launch.REPLACEMENT, supervised=True, fail_generation=False,
                  use_fallback=False, local_fallback=False, fail_publication=False, ingest_failures=0,
                  publication_rejections=0, publication_history_enabled=True,
                  lose_generation_callback=False, primary=None):
        weekly = launch == Launch.WEEKLY
        scheduled_at = datetime(2026, 12, 26 if weekly else 29, 2, 30, tzinfo=UTC)
        now = scheduled_at + timedelta(minutes=30)
        slot = Occurrence("weekly-engineering-reads" if weekly else "daily-tech-brief", scheduled_at)
        original_request = "weekly-2026-12-26" if weekly else "daily-2026-12-29"
        callback = f"http://127.0.0.1:{PORT}/webhook-waiting/17/attempt-1?signature=" + "a" * 64
        pending_ingest = ("ingest", 1, "live", "queued", callback, None, None, scheduled_at)
        original_reads = []
        triggered = []
        claimed = []
        completed = []
        uploads = []
        published_objects = []
        model_urls = []
        models = []
        notified = []
        writes = []
        alerts = []
        prior_artifact = None
        previous_result = None

        def trigger(request_id):
            triggered.append(request_id)

        def execute(sql, params):
            nonlocal prior_artifact, previous_result
            result = Mock()
            if "SELECT status, enqueued_at FROM cadence.steps" in sql:
                self.assertIn(launch, (Launch.DAILY, Launch.WEEKLY))
                self.assertEqual(params, (original_request,))
                result.fetchone.return_value = None if weekly else ("queued", now)
                return result
            if "SELECT step, attempt, scenario, status, callback" in sql:
                original_reads.append(params)
                result.fetchall.return_value = [pending_ingest]
                return result
            if "cadence.claim_step" in sql:
                claimed.append(params[0])
                step, attempt = next(steps)
                new_callback = callback.replace("/17/attempt-1", f"/18/attempt-{attempt}")
                result.fetchone.return_value = (params[0], step, attempt, "live", new_callback, prior_artifact)
            elif "cadence.finish_step" in sql:
                completed.append(params[:4])
                if params[3] == "succeeded":
                    prior_artifact = params[4]
                previous_result = params[:4]
                writes.append(params[0])
            elif "cadence.notify_step" in sql:
                writes.append(params[0])
            elif "SELECT run_id, step, attempt, scenario, status" in sql:
                self.assertTrue(lose_generation_callback)
                self.assertEqual(params[1:], ("publish", 1))
                result.fetchone.return_value = None
            else:
                self.fail(f"Unexpected queue operation: {sql}")
            return result

        date_path = ("cadence-briefs/weekly/2026-12-26.md" if weekly
                     else "cadence-briefs/daily/2026-12-29.md")

        def request(method, path, body=None):
            if method == "GET":
                if path == f"/storage/v1/object/authenticated/{date_path}" and published_objects:
                    return 200, published_objects[0]
                return 404, b'{"code":"NoSuchKey"}'
            self.assertEqual((method, path), ("POST", f"/storage/v1/object/{date_path}"))
            uploads.append((path, body))
            if len(uploads) <= publication_rejections:
                return 429, b""
            published_objects.append(body)
            if fail_publication:
                raise TimeoutError("Lost Storage acknowledgement")
            return 200, b""

        export = sample(n=2)
        export["workflow"]["id"] = slot.workflow
        export["shared"]["count"] = 1
        export["cutoff"] = scheduled_at.isoformat()
        for article in export["listings"][0]["pages"][0]["articles"]:
            article["published"] = (scheduled_at - (timedelta(days=6) if weekly
                                                    else timedelta(hours=2))).isoformat()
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
            return json.dumps(weekly_reply(inputs) if weekly else reply(inputs))

        def collect_feed(config, cutoff):
            nonlocal ingest_failures
            if ingest_failures:
                from cadence.ingest import TransientFeedError

                ingest_failures -= 1
                raise TransientFeedError("Feed unavailable")
            return dict(export, providers=config["providers"],
                        fallback_provider=config.get("fallback_provider"))

        def notify(base, url, payload):
            self.assertEqual(previous_result[:3], (payload["run_id"], payload["step"], payload["attempt"]))
            notified.append((url, payload["run_id"]))
            return not (lose_generation_callback and payload["step"] == "generate")

        ingest_attempts = min(ingest_failures + 1, 3)
        publication_attempts = (min(publication_rejections + 1, 3)
                                if publication_history_enabled else 1)
        ingest_exhausted = ingest_failures == 3
        publication_exhausted = publication_rejections == 3 and publication_history_enabled
        legacy_rejection = publication_rejections and not publication_history_enabled
        planned = [("ingest", n) for n in range(1, ingest_attempts + 1)]
        if not ingest_exhausted:
            planned.append(("generate", 1))
            if not fail_generation and not lose_generation_callback:
                planned.extend(("publish", n) for n in range(1, publication_attempts + 1))
        steps = iter(planned)
        queue = Mock()
        queue.execute.side_effect = execute
        clock = Mock(wraps=datetime)
        clock.now.return_value = now
        history = Mock(wraps=History())
        history.publication_lock = Mock(return_value=nullcontext())
        history.begin_delivery = Mock(side_effect=lambda previous, pending, origin: history.update(previous, pending))
        history.record_publication_failure = Mock()
        storage = Mock()
        storage.request.side_effect = request
        child_terminated = Mock(return_value=True)
        check_expired = child_terminated if launch == Launch.REPLACEMENT else None
        with TemporaryDirectory() as folder:
            home = Path(folder)
            if primary is None:
                primary = {"kind": "codex", "model": "gpt-6-luna", "authorized": True}
            if primary["kind"] == "codex":
                (home / "auth.json").touch()
            config = home / "feeds.json"
            settings = {
                "workflow": {"id": slot.workflow},
                "providers": [primary],
            }
            if use_fallback:
                settings["fallback_provider"] = {
                    "kind": "ollama" if local_fallback else "codex",
                    "model": "backup", "authorized": True,
                }
            config.write_text(json.dumps(settings))
            with (
                patch.dict("os.environ", {"CADENCE_CODEX_HOME": str(home),
                                          "CADENCE_RESUME_SLOT": slot.id if supervised else ""}),
                patch("cadence.n8n.worker.shutil.which", return_value="/fake/codex"),
                patch("cadence.n8n.worker.datetime", clock),
                patch("cadence.n8n.worker._trigger", side_effect=trigger) as daily_trigger,
                patch("cadence.n8n.worker._post_trigger") as weekly_trigger,
                patch("cadence.n8n.worker.collect", side_effect=collect_feed) as collect,
                patch("cadence.n8n.worker.notify", side_effect=notify),
                patch("cadence.cli.PROVIDERS", {"codex": generate, "ollama": generate}),
                patch("subprocess.check_output", side_effect=OSError("unavailable")),
                patch("cadence.postgres_history.PostgresHistory", return_value=history),
                patch("psycopg.connect", side_effect=lambda *args, **kwargs: nullcontext(queue)),
                redirect_stdout(StringIO()),
            ):
                if lose_generation_callback:
                    with self.assertRaisesRegex(RuntimeError, "Action result saved"):
                        run(config, home / "work", "fake", storage, scheduled=slot,
                            child_terminated=check_expired, report_alert=alerts.append)
                    marker = home / "work" / original_request / ".publish-pending"
                    if launch == Launch.DAILY and supervised:
                        self.assertEqual(marker.read_text(), slot.id)
                        self.assertFalse(alerts)
                        self.assertFalse(uploads)
                        return
                    self.assertFalse(marker.exists())
                    partial = history.read(slot.id)
                    self.assertTrue(Path(partial.artifact).is_file())
                    self.assertEqual((partial.status, partial.delivery_attempts), ("partial_success", 0))
                    self.assertEqual(alerts, [
                        FailureEvent(slot.workflow, slot.id, "publish", Outcome.PARTIAL_SUCCESS)
                    ])
                    self.assertFalse(uploads)
                    return
                if fail_generation:
                    with self.assertRaisesRegex(RuntimeError, "Check n8n and history"):
                        run(config, home / "work", "fake", storage, scheduled=slot,
                            child_terminated=check_expired, report_alert=alerts.append)
                    self.assertEqual(alerts, [
                        FailureEvent(slot.workflow, slot.id, "generate", Outcome.INTERVENTION_REQUIRED)
                    ])
                    self.assertFalse(uploads)
                    self.assertEqual(history.read(slot.id).status, "generation_failed")
                    return
                if ingest_exhausted:
                    with self.assertRaisesRegex(RuntimeError, "Check n8n and history"):
                        run(config, home / "work", "fake", storage, scheduled=slot,
                            child_terminated=check_expired, report_alert=alerts.append)
                    self.assertEqual(alerts, [
                        FailureEvent(slot.workflow, slot.id, "ingest", Outcome.RETRIES_EXHAUSTED)
                    ])
                    self.assertEqual([entry[3] for entry in completed], ["transient", "transient", "failed"])
                    self.assertFalse(models)
                    self.assertFalse(uploads)
                    self.assertEqual(history.read(slot.id).status, "generation_failed")
                    history.claim.assert_called_once()
                    self.assertEqual([call.args[1] for call in collect.call_args_list], [scheduled_at] * 3)
                    return
                if fail_publication or publication_exhausted or legacy_rejection:
                    with self.assertRaisesRegex(RuntimeError, "Check n8n and history"):
                        run(config, home / "work", "fake", storage, scheduled=slot,
                            child_terminated=check_expired, report_alert=alerts.append,
                            publication_history_enabled=publication_history_enabled)
                    self.assertEqual(alerts, [
                        FailureEvent(slot.workflow, slot.id, "publish", Outcome.PARTIAL_SUCCESS
                                     if publication_exhausted else Outcome.DELIVERY_UNCERTAIN)
                    ])
                    self.assertEqual(len(uploads), publication_attempts)
                    self.assertEqual(history.read(slot.id).delivery_attempts, publication_attempts)
                    self.assertEqual(history.read(slot.id).status,
                                     "partial_success" if publication_history_enabled else "publishing")
                    if legacy_rejection:
                        history.begin_delivery.assert_not_called()
                    else:
                        origins = [call.args[2] for call in history.begin_delivery.call_args_list]
                        self.assertEqual(origins, ["initial"] + ["automatic"] * (publication_attempts - 1))
                    self.assertEqual(len(models), 1)
                    return
                draft = run(config, home / "work", "fake", storage, scheduled=slot,
                            child_terminated=check_expired,
                            report_alert=alerts.append, extended_generation=local_fallback)
                self.assertFalse(alerts)
                self.assertEqual(models[0], primary["model"])
                if weekly:
                    daily_trigger.assert_not_called()
                    weekly_trigger.assert_called_once_with("weekly-2026-12-26", "cadence-weekly")
                    self.assertTrue(draft.read_bytes().startswith(b"# Weekly Engineering Reads\n"))
            if use_fallback:
                self.assertEqual(models, ["gpt-6-luna", "backup"])
                attempts = json.loads(draft.with_suffix(".models.json").read_text())
                self.assertEqual([(a["role"], a["model"], a["succeeded"]) for a in attempts],
                                 [("primary", "gpt-6-luna", False), ("fallback", "backup", True)])
            self.assertEqual(len(uploads), publication_attempts)
            self.assertEqual(published_objects, [draft.read_bytes()])
            self.assertTrue(all(content == draft.read_bytes() for _, content in uploads))
            self.assertEqual(history.read(slot.id).artifact, str(draft))
            self.assertEqual([call.args[1] for call in collect.call_args_list],
                             [scheduled_at] * ingest_attempts)

        if launch != Launch.REPLACEMENT:
            child_terminated.assert_not_called()
            self.assertFalse(original_reads)
            fresh_request = original_request
        else:
            child_terminated.assert_called_once_with("17")
            self.assertEqual(original_reads, [(original_request,)])
            fresh_request, = triggered
            self.assertEqual(UUID(fresh_request).version, 4)
            self.assertNotEqual(fresh_request, original_request)
        self.assertEqual(claimed, [fresh_request] * len(planned))
        self.assertEqual(writes, [fresh_request] * (2 * len(planned)))
        history.claim.assert_called_once()
        self.assertEqual(completed, [
            (fresh_request, step, attempt,
             "transient" if ((step == "ingest" and attempt < ingest_attempts)
                             or (step == "publish" and attempt < publication_attempts))
             else "succeeded") for step, attempt in planned
        ])
        finished = history.read(slot.id)
        self.assertEqual((finished.scheduled_at, finished.started_at), (scheduled_at, now))
        self.assertEqual((finished.status, finished.delivery_attempts), ("published", publication_attempts))
        self.assertEqual([call.args[2] for call in history.begin_delivery.call_args_list],
                         ["initial"] + ["automatic"] * (publication_attempts - 1))
        self.assertEqual(notified, [
            (callback.replace("/17/attempt-1", f"/18/attempt-{attempt}"), fresh_request)
            for _, attempt in planned
        ])
        self.assertEqual(model_urls, ["https://example.org/story/0"])
