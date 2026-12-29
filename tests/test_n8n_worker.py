"""Offline probes for the n8n worker's action and notification contracts."""

import unittest

from cadence.n8n.callbacks import notify
from tools.n8n_sandbox.worker import execute


class ActionTests(unittest.TestCase):
    def test_each_action_uses_the_previous_result(self):
        _, snapshot = execute("ingest", "normal", 1)
        _, brief = execute("generate", "normal", 1, snapshot)
        self.assertIn("### [A smaller index](<https://example.org/index>)", brief)
        self.assertEqual(brief.count("### ["), 5)
        self.assertEqual(execute("publish", "normal", 1, brief), ("succeeded", brief))

    def test_only_explicit_transient_failure_can_recover_on_retry(self):
        _, snapshot = execute("ingest", "normal", 1)
        self.assertEqual(execute("generate", "transient", 1, snapshot), ("transient", None))
        self.assertEqual(execute("generate", "transient", 2, snapshot)[0], "succeeded")
        self.assertEqual(execute("generate", "contract", 1, snapshot), ("contract", None))
        self.assertEqual(execute("generate", "normal", 1, "{}"), ("contract", None))


class NotificationTests(unittest.TestCase):
    def test_rejects_callback_outside_local_wait_endpoint_before_posting(self):
        origin = "http://127.0.0.1:5678"
        for base, url in [
            (origin, "http://example.org/webhook-waiting/12"),
            (origin, origin + "@example.org/webhook-waiting/12"),
            (origin, origin + "/rest/credentials"),
            (origin, origin + "/webhook-waiting/12/../bad"),
            ("http://example.org", "http://example.org/webhook-waiting/12"),
        ]:
            with self.subTest(url=url), self.assertRaises(ValueError):
                notify(base, url, {}, send=lambda *_: self.fail("unexpected request"))

    def test_only_the_notification_retries_after_failed_acknowledgement(self):
        base = "http://127.0.0.1:5678"
        path = "/webhook-waiting/9/generate?signature=" + "a" * 64
        signal = {"run_id": "5", "step": "generate", "attempt": 1}
        for codes, acknowledged in [([404, TimeoutError(), 503, 204], True), ([503] * 4, False)]:
            with self.subTest(codes=codes):
                calls = []
                outcomes = iter(codes)

                def post(*args):
                    calls.append(args)
                    code = next(outcomes)
                    if isinstance(code, Exception):
                        raise code
                    return code

                self.assertEqual(notify(base, base + path, signal, send=post,
                                        sleep=lambda delay: None), acknowledged)
                self.assertEqual(calls, [(5678, path, signal)] * 4)


class LiveCallbackTests(unittest.TestCase):
    def test_lost_ack_continues_only_with_matching_queued_successor(self):
        from unittest.mock import Mock, patch
        from cadence.n8n.worker import finish_action

        queue = Mock()
        queue.execute.return_value.fetchone.return_value = ("r", "generate", 1, "live", "queued")
        with patch("cadence.n8n.worker.notify", return_value=False) as notify:
            finish_action(queue, ("r", "ingest", 1), "callback", "succeeded", "articles")
        notify.assert_called_once()
        self.assertEqual(queue.execute.call_args.args[1], ("r", "generate", 1))
        self.assertEqual(sum("finish_step" in call.args[0] for call in queue.execute.call_args_list), 1)

    def test_missing_ack_requires_review_without_evidence_of_progress(self):
        from unittest.mock import Mock, patch
        from cadence.n8n.worker import finish_action

        for row in (None, ("other", "publish", 1, "live", "queued"),
                    ("r", "publish", 1, "live", "running"),
                    ("r", "publish", 2, "live", "queued")):
            with self.subTest(row=row), patch("cadence.n8n.worker.notify", return_value=False):
                queue = Mock()
                queue.execute.return_value.fetchone.return_value = row
                with self.assertRaisesRegex(RuntimeError, "Action result saved"):
                    finish_action(queue, ("r", "generate", 1), "callback", "succeeded", "draft")

    def test_lost_ack_after_publication_never_dispatches_more_work(self):
        from unittest.mock import Mock, patch
        from cadence.n8n.worker import finish_action

        queue = Mock()
        with patch("cadence.n8n.worker.notify", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "Action result saved"):
                finish_action(queue, ("r", "publish", 1), "callback", "succeeded", "draft")
        self.assertEqual(queue.execute.call_count, 2)

    def test_lost_transient_ack_requires_exact_next_attempt(self):
        from unittest.mock import Mock, patch
        from cadence.n8n.worker import finish_action

        with patch("cadence.n8n.worker.notify", return_value=False):
            queue = Mock()
            queue.execute.return_value.fetchone.return_value = ("r", "publish", 2, "live", "queued")
            finish_action(queue, ("r", "publish", 1), "callback", "transient", None)
            self.assertEqual(queue.execute.call_args.args[1], ("r", "publish", 2))

            for queued in (("r", "publish", 3, "live", "queued"),
                           ("r", "publish", 2, "live", "running"),
                           ("r", "generate", 2, "live", "queued"),
                           None):
                with self.subTest(queued=queued):
                    queue.execute.return_value.fetchone.return_value = queued
                    with self.assertRaisesRegex(RuntimeError, "Action result saved"):
                        finish_action(queue, ("r", "publish", 1), "callback", "transient", None)
