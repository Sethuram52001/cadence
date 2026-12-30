import hashlib
import io
import json
import unittest
from contextlib import contextmanager, nullcontext, redirect_stdout
from dataclasses import replace
from datetime import datetime, timezone
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from cadence.execution import Occurrence, PublicationInProgress, Run, UncertainDelivery
from cadence.n8n.drafts import save_receipt

BRIEF = b"# Technology Brief\n\nOriginal story\n"
REQUEST = "daily-2026-12-28"
OCCURRENCE = Occurrence("daily-tech-brief", datetime(2026, 12, 28, 2, 30, tzinfo=timezone.utc))
PATH = "/storage/v1/object/cadence-briefs/daily/2026-12-28.md"
READ = PATH.replace("/object/", "/object/authenticated/")
MISSING = (404, json.dumps({"code": "NoSuchKey"}).encode())


class History:
    def __init__(self, run):
        self.run = run
        self.failures = []
        self.origins = []
        self.partial_successes = []
        self.locked = False
        self.fail_update = False

    @contextmanager
    def publication_lock(self, _):
        if self.locked:
            raise PublicationInProgress("Publication is already in progress")
        self.locked = True
        try:
            yield
        finally:
            self.locked = False

    def read(self, run_id):
        if self.run.id != run_id:
            raise KeyError(run_id)
        return self.run

    def update(self, previous, updated):
        if self.fail_update:
            raise OSError("History unavailable")
        if self.run != previous or not self.locked:
            raise AssertionError("Run changed without a publication claim")
        self.run = updated

    def record_publication_failure(self, *failure):
        self.failures.append(failure)

    def begin_delivery(self, previous, pending, origin):
        self.update(previous, pending)
        self.origins.append((pending.delivery_attempts, origin))

    def record_partial_success(self, previous, partial):
        self.update(previous, partial)
        self.partial_successes.append(partial.delivery_attempts)


class Storage:
    def __init__(self, reply=MISSING):
        self.reply = reply
        self.uploads = []
        self.after_upload = None

    def request(self, method, path, body=None):
        if method == "GET" and path == READ:
            return self.reply
        if method == "POST" and path == PATH and body == BRIEF:
            self.uploads.append((path, body))
            self.reply = (200, body)
            if self.after_upload:
                self.after_upload()
            return 200, b""
        raise AssertionError((method, path, body))


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name).resolve()
        filename = hashlib.sha256(OCCURRENCE.id.encode()).hexdigest() + ".md"
        self.draft = self.work / REQUEST / "artifacts" / filename
        self.draft.parent.mkdir(parents=True)
        self.draft.write_bytes(BRIEF)
        save_receipt(self.draft)
        self.history = History(Run(OCCURRENCE.id, OCCURRENCE.scheduled_at, OCCURRENCE.scheduled_at,
                                   str(self.draft), "publishing", 1))
        self.storage = Storage()

    def recover(self, **options):
        from cadence.n8n.recovery import recover_publication

        def generated_artifacts(path):
            if path != str(self.draft):
                raise AssertionError(path)
            return [REQUEST]

        return recover_publication(self.history, generated_artifacts, self.storage, self.work,
                                   OCCURRENCE.id, **options)

    def test_exact_readback_confirms_original_publication_without_resending(self):
        self.storage.reply = (200, BRIEF)
        run = self.recover()
        self.assertEqual((run.status, run.delivery_attempts), ("published", 1))
        self.assertEqual(self.storage.uploads, [])

    def resume(self, requests=None):
        from cadence.n8n.recovery import resume_first_publication

        def generated_artifacts(path):
            self.assertEqual(path, str(self.draft))
            return [REQUEST] if requests is None else requests

        return resume_first_publication(self.history, generated_artifacts, self.storage, self.work,
                                        OCCURRENCE)

    def test_interrupted_handoff_resumes_the_first_delivery_under_the_original_run(self):
        self.history.run = replace(self.history.run, status="partial_success", delivery_attempts=0)
        self.history.partial_successes = [0]
        run = self.resume()
        self.assertEqual((run.id, run.status, run.delivery_attempts), (OCCURRENCE.id, "published", 1))
        self.assertEqual(self.history.origins, [(1, "initial")])
        self.assertEqual(self.history.partial_successes, [0])
        self.assertEqual(self.storage.uploads, [(PATH, BRIEF)])

    def test_wake_requires_receipt_even_when_storage_matches(self):
        self.history.run = replace(self.history.run, status="ready", delivery_attempts=0)
        self.draft.with_suffix(".sha256").unlink()
        self.storage.reply = (200, BRIEF)
        with self.assertRaisesRegex(ValueError, "receipt"):
            self.resume()
        self.assertEqual(self.history.run.status, "ready")

    def test_wake_cannot_take_over_a_manual_generation_request(self):
        request = "dbd7e1b7-f414-4d46-936b-1f331f2f9f40"
        self.draft.parent.parent.rename(self.work / request)
        self.draft = self.work / request / "artifacts" / self.draft.name
        self.history.run = replace(self.history.run, status="ready", delivery_attempts=0,
                                   artifact=str(self.draft))
        with self.assertRaisesRegex(ValueError, "generation record"):
            self.resume([request])
        self.assertEqual(self.storage.uploads, [])

    def test_wake_reconciles_an_object_that_appears_before_partial_delivery(self):
        self.history.run = replace(self.history.run, status="partial_success", delivery_attempts=0)
        self.storage = Mock()
        self.storage.request.side_effect = [MISSING, (200, BRIEF)]
        run = self.resume()
        self.assertEqual((run.status, run.delivery_attempts), ("published", 0))
        self.assertEqual(self.history.origins, [])

    def test_wake_cannot_repeat_an_unconfirmed_delivery(self):
        self.history.run = replace(self.history.run, status="ready", delivery_attempts=0)
        self.storage.after_upload = lambda: setattr(self.storage, "reply", MISSING)
        with self.assertRaises(UncertainDelivery):
            self.resume()
        self.assertEqual(self.history.run.status, "partial_success")
        self.assertEqual(self.history.failures, [(OCCURRENCE.id, 1, "UncertainDelivery")])
        with self.assertRaisesRegex(ValueError, "unattempted"):
            self.resume()
        self.assertEqual(self.storage.uploads, [(PATH, BRIEF)])

    def test_wake_rejects_conflicting_or_unknown_storage_before_first_create(self):
        self.history.run = replace(self.history.run, status="ready", delivery_attempts=0)
        for reply in [(200, b"Another brief"), (403, b"Denied"), (503, b"Unavailable")]:
            with self.subTest(reply=reply):
                self.storage.reply = reply
                with self.assertRaises(UncertainDelivery):
                    self.resume()
        self.assertEqual(self.history.origins, [])
        self.assertEqual(self.storage.uploads, [])

    def test_even_a_missing_response_needs_independent_absence_confirmation(self):
        with self.assertRaises(UncertainDelivery):
            self.recover()
        self.assertEqual(self.storage.uploads, [])
        self.assertEqual(self.history.run.delivery_attempts, 1)

    def test_manual_recovery_keeps_prior_partial_success_failure(self):
        from cadence.execution import ExecutionEngine

        original_failure = (OCCURRENCE.id, 1, "UncertainDelivery")
        self.history.record_publication_failure(*original_failure)
        engine = ExecutionEngine(self.history, lambda _: self.fail("Draft already generated"),
                                 clock=lambda: OCCURRENCE.scheduled_at)
        with self.history.publication_lock(OCCURRENCE.id):
            partial = engine.mark_partial(OCCURRENCE.id)
        self.assertEqual(partial.status, "partial_success")

        recovered = self.recover(confirmed_absent=True)

        self.assertEqual((recovered.id, recovered.status, recovered.delivery_attempts),
                         (OCCURRENCE.id, "published", 2))
        self.assertEqual(self.history.origins, [(2, "manual")])
        self.assertEqual(self.history.failures, [original_failure])
        self.assertEqual(self.history.partial_successes, [1])
        self.assertEqual(self.storage.uploads, [(PATH, BRIEF)])

    def test_confirmed_absence_reuses_draft_and_counts_one_new_attempt(self):
        run = self.recover(confirmed_absent=True)
        self.assertEqual((run.status, run.delivery_attempts), ("published", 2))
        self.assertEqual(self.storage.uploads, [(PATH, BRIEF)])
        self.assertEqual(self.draft.read_bytes(), BRIEF)
        self.assertEqual(self.recover(), run)
        self.assertEqual(len(self.storage.uploads), 1)

    def test_legacy_history_can_retry_without_recording_an_origin(self):
        recovered = self.recover(confirmed_absent=True, publication_history_enabled=False)
        self.assertEqual((recovered.status, recovered.delivery_attempts), ("published", 2))
        self.assertEqual(self.history.origins, [])
        self.assertEqual(len(self.storage.uploads), 1)

    def test_conflicting_or_denied_readback_never_uploads(self):
        for reply in [(200, b"Another brief"), (403, b"Denied"), (503, b"Unavailable")]:
            with self.subTest(reply=reply):
                self.storage.reply = reply
                with self.assertRaises(UncertainDelivery):
                    self.recover(confirmed_absent=True)
        self.assertEqual(self.storage.uploads, [])
        self.assertEqual(self.history.run.delivery_attempts, 1)

    def test_acceptance_before_a_history_outage_is_reconciled(self):
        def lose_connection():
            self.history.fail_update = True

        self.storage.after_upload = lose_connection
        with self.assertRaises(OSError):
            self.recover(confirmed_absent=True)
        self.history.fail_update = False
        self.assertEqual(self.history.run.status, "publishing")
        recovered = self.recover()
        self.assertEqual((recovered.status, recovered.delivery_attempts), ("published", 2))
        self.assertEqual(len(self.storage.uploads), 1)

    def test_in_progress_publication_prevents_another_attempt(self):
        with self.history.publication_lock(OCCURRENCE.id):
            with self.assertRaisesRegex(RuntimeError, "already in progress"):
                self.recover(confirmed_absent=True)
        self.assertEqual(self.storage.uploads, [])

    def test_missing_local_artifact_cannot_be_replaced(self):
        self.draft.unlink()
        with self.assertRaisesRegex(ValueError, "missing"):
            self.recover(confirmed_absent=True)
        self.assertEqual(self.storage.uploads, [])

    def test_deleted_published_object_is_not_republished(self):
        self.history.run = replace(self.history.run, status="published")
        with self.assertRaises(UncertainDelivery):
            self.recover(confirmed_absent=True)
        self.assertEqual(self.storage.uploads, [])

    def test_legacy_draft_can_only_reconcile_matching_existing_object(self):
        self.draft.with_suffix(".sha256").unlink()
        with self.assertRaisesRegex(ValueError, "predates integrity receipts"):
            self.recover(confirmed_absent=True)
        self.storage.reply = (200, BRIEF)
        self.assertEqual(self.recover().status, "published")
        self.assertEqual(self.storage.uploads, [])

    def test_edited_draft_cannot_be_uploaded(self):
        self.draft.write_bytes(b"# Technology Brief\nEdited after generation\n")
        with self.assertRaisesRegex(ValueError, "cannot be verified"):
            self.recover(confirmed_absent=True)
        self.assertEqual(self.storage.uploads, [])

    @unittest.skipUnless(find_spec("psycopg"), "Recovery CLI needs the optional remote extra")
    def test_recovery_command_uses_original_run_and_reports_reconciled_delivery(self):
        from cadence.n8n import supabase
        from cadence.n8n.recovery import main

        self.storage.reply = (200, BRIEF)
        (self.work / "connection.json").write_text('{"project":"trial"}')
        (self.work / "installed").write_text("trial")
        results = self.work / "results"
        results.mkdir()
        request = results / REQUEST
        self.draft.parent.parent.rename(request)
        draft = request / "artifacts" / self.draft.name
        self.history.run = replace(self.history.run, artifact=str(draft))
        queue = Mock()
        queue.execute.return_value.fetchall.return_value = [(REQUEST,)]
        output = io.StringIO()

        with (patch.object(supabase, "HOME", self.work),
              patch.object(supabase, "open_worker_db", return_value=nullcontext(queue)),
              patch.object(supabase, "worker_dsn", return_value="fake"),
              patch.object(supabase, "publisher_storage", return_value=nullcontext(self.storage)),
              patch("cadence.n8n.keychain.credentials", return_value=("password", "key", "publisher")),
              patch("cadence.postgres_history.PostgresHistory", return_value=self.history),
              redirect_stdout(output)):
            self.assertEqual(main([OCCURRENCE.id]), 0)

        self.assertEqual(queue.execute.call_args.args[1], (str(draft),))
        self.assertEqual(json.loads(output.getvalue()), {
            "id": OCCURRENCE.id, "status": "published", "attempts": 1,
        })
        self.assertEqual(self.storage.uploads, [])


class PublicationRetryClassificationTests(unittest.TestCase):
    def test_rate_limit_with_absent_readback_is_explicitly_retryable(self):
        from cadence.execution import RetryablePublication
        from cadence.notes import BriefDestination

        storage = Mock()
        storage.request.side_effect = [
            (429, b'{"message":"rate limit"}'),
            (404, b'{"code":"NoSuchKey"}'),
        ]
        destination = BriefDestination(storage, OCCURRENCE.scheduled_at.date(), BRIEF,
                                       confirmed_absent=False, allow_retry=True)
        with self.assertRaises(RetryablePublication):
            destination.publish(OCCURRENCE.id, "ignored")
        self.assertEqual(storage.request.call_count, 2)

    def test_automatic_retry_reconciles_existing_exact_object_without_resending(self):
        from cadence.execution import ExecutionEngine
        from cadence.notes import BriefDestination

        run = Run(OCCURRENCE.id, OCCURRENCE.scheduled_at, OCCURRENCE.scheduled_at,
                  "saved draft", "retryable_publication", 1)
        history = History(run)
        storage = Storage((200, BRIEF))
        destination = BriefDestination(storage, OCCURRENCE.scheduled_at.date(), BRIEF,
                                       confirmed_absent=False, allow_retry=True)
        engine = ExecutionEngine(history, lambda _: self.fail("Draft already generated"),
                                 clock=lambda: run.started_at)
        with history.publication_lock(run.id):
            completed = engine.deliver(run.id, destination, delivery_origin="automatic")

        self.assertEqual((completed.status, completed.delivery_attempts), ("published", 1))
        self.assertEqual(history.origins, [])
        self.assertEqual(storage.uploads, [])

    def test_ambiguous_or_conflicting_storage_outcome_never_becomes_retryable(self):
        from cadence.notes import BriefDestination

        for status, readback in ((429, (403, b"Forbidden")), (429, (200, b"different")),
                                 (503, MISSING)):
            with self.subTest(status=status, readback=readback):
                storage = Mock()
                storage.request.side_effect = [(status, b""), readback]
                destination = BriefDestination(storage, OCCURRENCE.scheduled_at.date(), BRIEF,
                                               confirmed_absent=False, allow_retry=True)
                with self.assertRaises(UncertainDelivery):
                    destination.publish(OCCURRENCE.id, "saved draft")
                self.assertEqual(storage.request.call_count, 2)


class WeeklyRecoveryTests(unittest.TestCase):
    def test_weekly_readback_reconciles_the_weekly_object_on_the_original_run(self):
        from cadence.artifacts import brief_artifact_path
        from cadence.editions import WEEKLY
        from cadence.n8n.recovery import recover_publication

        when = datetime(2027, 1, 2, 2, 30, tzinfo=timezone.utc)
        occurrence = Occurrence(WEEKLY.workflow, when)
        request = "weekly-2027-01-02"
        content = b"# Weekly Engineering Reads\n\nAn engineering article\n"
        with TemporaryDirectory() as folder:
            work = Path(folder).resolve()
            draft = brief_artifact_path(work / request, occurrence.id)
            draft.parent.mkdir(parents=True)
            draft.write_bytes(content)
            save_receipt(draft, edition=WEEKLY)
            history = History(Run(occurrence.id, when, when, str(draft), "publishing", 1))
            storage = Mock()
            storage.request.return_value = (200, content)
            run = recover_publication(history, lambda _: [request], storage, work, occurrence.id)
        storage.request.assert_called_once_with(
            "GET", "/storage/v1/object/authenticated/cadence-briefs/weekly/2027-01-02.md"
        )
        self.assertEqual((run.id, run.status, run.delivery_attempts), (occurrence.id, "published", 1))
