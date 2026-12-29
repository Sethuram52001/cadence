import unittest

from cadence.n8n.notifications import FailureEvent, Outcome, Receipt, report_failure


class InMemoryReceipts:
    def __init__(self):
        self.receipts = {}

    def claim(self, incident):
        if incident in self.receipts:
            return self.receipts[incident]
        self.receipts[incident] = Receipt.UNCERTAIN
        return None

    def mark_sent(self, incident):
        self.receipts[incident] = Receipt.SENT


class FailureNotificationsTests(unittest.TestCase):
    def test_exhausted_attempts_send_one_actionable_alert_on_replay(self):
        event = FailureEvent("Technology Brief", "daily-2026-12-28", "ingest",
                             Outcome.RETRIES_EXHAUSTED)
        receipts = InMemoryReceipts()
        messages = []

        self.assertEqual(report_failure(event, receipts, messages.append), Receipt.SENT)
        self.assertEqual(report_failure(event, receipts, messages.append), Receipt.SENT)
        self.assertEqual(len(messages), 1)
        self.assertEqual(
            messages[0],
            "Technology Brief run daily-2026-12-28 stopped at ingest. Retries are exhausted. "
            "Inspect the execution in n8n and check the Cadence worker log.",
        )

    def test_pending_and_recovered_runs_stay_quiet(self):
        receipts = InMemoryReceipts()
        messages = []

        for outcome in (Outcome.RETRY_PENDING, Outcome.RECOVERED):
            with self.subTest(outcome=outcome):
                event = FailureEvent("Technology Brief", "daily-2026-12-28", "publish", outcome)
                self.assertIsNone(report_failure(event, receipts, messages.append))

        self.assertEqual(messages, [])
        self.assertEqual(receipts.receipts, {})

    def test_publication_failures_offer_recovery_specific_to_the_outcome(self):
        receipts = InMemoryReceipts()
        messages = []
        partial = FailureEvent("Technology Brief", "daily-2026-12-28", "publish",
                               Outcome.PARTIAL_SUCCESS)
        uncertain = FailureEvent("Technology Brief", "daily-2026-12-29", "publish",
                                 Outcome.DELIVERY_UNCERTAIN)

        self.assertEqual(report_failure(partial, receipts, messages.append), Receipt.SENT)
        self.assertEqual(report_failure(uncertain, receipts, messages.append), Receipt.SENT)

        self.assertEqual(len(messages), 2)
        self.assertIn("Recover publication using the saved brief", messages[0])
        self.assertIn("Check the persisted run and Storage", messages[1])

    def test_lost_sender_acknowledgement_preserves_uncertainty_on_replay(self):
        event = FailureEvent("Technology Brief", "daily-2026-12-28", "publish",
                             Outcome.DELIVERY_UNCERTAIN)
        receipts = InMemoryReceipts()
        messages = []

        def send(message):
            messages.append(message)
            raise TimeoutError("Acknowledgement lost")

        self.assertEqual(report_failure(event, receipts, send), Receipt.UNCERTAIN)
        self.assertEqual(report_failure(event, receipts, send), Receipt.UNCERTAIN)
        self.assertEqual(len(messages), 1)

    def test_report_in_progress_prevents_a_second_send(self):
        event = FailureEvent("Technology Brief", "daily-2026-12-28", "publish",
                             Outcome.DELIVERY_UNCERTAIN)
        receipts = InMemoryReceipts()
        overlapping_messages = []
        overlapping_receipts = []

        def send(_):
            overlapping_receipts.append(report_failure(event, receipts, overlapping_messages.append))

        self.assertEqual(report_failure(event, receipts, send), Receipt.SENT)
        self.assertEqual(overlapping_receipts, [Receipt.UNCERTAIN])
        self.assertEqual(overlapping_messages, [])


class LocalNotificationTests(unittest.TestCase):
    def test_opt_in_alert_is_sent_once_across_reporter_instances(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from cadence.n8n.notifications import local_reporter

        event = FailureEvent("Technology Brief", "daily-2026-12-28", "generate",
                             Outcome.RETRIES_EXHAUSTED)
        messages = []
        with TemporaryDirectory() as directory:
            home = Path(directory)
            self.assertIsNone(local_reporter(home, send=messages.append))
            (home / "notifications.enabled").touch()
            self.assertEqual(local_reporter(home, send=messages.append)(event), Receipt.SENT)
            self.assertEqual(local_reporter(home, send=messages.append)(event), Receipt.SENT)
        self.assertEqual(len(messages), 1)
