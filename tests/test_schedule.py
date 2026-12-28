from datetime import UTC, date, datetime, time
import unittest

from cadence.schedule import DailySchedule, run_due
from tests.test_execution import History


class ScheduleTest(unittest.TestCase):
    def setUp(self):
        self.schedule = DailySchedule("daily", time(8), "Asia/Kolkata", "remote")
        self.now = datetime(2026, 12, 23, 6, 30, tzinfo=UTC)

    def test_remote_trigger_uses_the_due_local_day_and_includes_exact_start(self):
        start = datetime(2026, 12, 23, 2, 30, tzinfo=UTC)
        self.assertIsNone(self.schedule.due(start.replace(minute=29), "remote"))
        self.assertEqual(self.schedule.due(start, "remote").scheduled_at, start)
        self.assertEqual(self.schedule.due(self.now, "remote").id,
                         "daily:2026-12-23T02:30:00+00:00")
        self.assertIsNone(self.schedule.due(self.now, "local"))

    def test_local_wake_can_select_an_overdue_day_across_a_clock_change(self):
        schedule = DailySchedule("daily", time(8), "America/New_York", "local")
        wake = datetime(2026, 3, 8, 16, tzinfo=UTC)
        self.assertEqual(schedule.due(wake, "local", day=date(2026, 3, 7)).scheduled_at,
                         datetime(2026, 3, 7, 13, tzinfo=UTC))
        self.assertEqual(schedule.due(wake, "local").scheduled_at,
                         datetime(2026, 3, 8, 12, tzinfo=UTC))
        self.assertIsNone(schedule.due(wake, "local", day=date(2026, 3, 9)))

    def test_invalid_schedule_or_naive_clock_cannot_use_machine_defaults(self):
        with self.assertRaises(ValueError):
            self.schedule.due(self.now.replace(tzinfo=None), "remote")
        with self.assertRaises(ValueError):
            DailySchedule("daily", time(8, tzinfo=UTC), "Asia/Kolkata", "remote")
        with self.assertRaises(ValueError):
            DailySchedule("daily", time(8), "UTC", "other")

    def test_duplicate_triggers_and_mac_wake_publish_once(self):
        history = History()
        generated = []
        delivered = []

        def generate(occurrence):
            generated.append(occurrence.id)
            self.assertIsNone(trigger("remote"))  # Overlap while the first run is generating.
            return "saved.md"

        class Destination:
            def publish(self, key, artifact):
                delivered.append((key, artifact))

        def trigger(owner):
            return run_due(self.schedule, owner, history, generate, lambda _: Destination(),
                           clock=lambda: self.now)

        self.assertIsNone(trigger("local"))
        run = trigger("remote")
        self.now = self.now.replace(hour=7)
        self.assertIsNone(trigger("remote"))
        self.assertIsNone(trigger("local"))
        self.assertEqual(history.read(run.id).status, "published")
        self.assertEqual(run.scheduled_at, datetime(2026, 12, 23, 2, 30, tzinfo=UTC))
        self.assertEqual(run.started_at, datetime(2026, 12, 23, 6, 30, tzinfo=UTC))
        self.assertEqual(generated, [run.id])
        self.assertEqual(delivered, [(run.id, "saved.md")])

    def test_history_outage_stops_before_generation(self):
        history = History()
        history.available = False
        with self.assertRaises(ConnectionError):
            run_due(self.schedule, "remote", history, self.fail, self.fail, clock=lambda: self.now)
        self.assertEqual(history.runs, {})

    def test_a_skipped_calendar_date_cannot_claim_the_following_day(self):
        schedule = DailySchedule("daily", time(8), "Pacific/Apia", "local")
        self.assertIsNone(schedule.due(self.now, "local", day=date(2011, 12, 30)))
