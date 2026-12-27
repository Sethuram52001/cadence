from datetime import date, datetime, timezone
import unittest
from unittest import mock

from cadence.execution import UncertainDelivery
from cadence.notes import publish_brief
from tests.test_execution import History


BRIEF = b"# Technology Brief\n\n[Source](https://example.org/article)\n"


class Storage:
    project = "example"

    def __init__(self):
        self.objects = {}

    def request(self, method, path, body=None):
        if method == "POST":
            if path in self.objects:
                return 409, b""
            self.objects[path] = body
            return 200, b""
        if method == "GET":
            key = path.replace("/object/authenticated/", "/object/")
            if key in self.objects:
                return 200, self.objects[key]
            return 404, b'{"code":"NoSuchKey"}'
        raise AssertionError(method)


class PublicationHistory(History):
    def __init__(self):
        super().__init__()
        self.failures = []

    def record_publication_failure(self, run_id, attempt, reason):
        self.failures.append((run_id, attempt, reason))


class NotesTest(unittest.TestCase):
    def setUp(self):
        self.storage = Storage()
        self.history = PublicationHistory()

    def publish(self, day=20, content=BRIEF):
        return publish_brief(self.history, self.storage, date(2026, 12, day),
                             content, datetime(2026, 12, 23, tzinfo=timezone.utc))

    def test_three_days_are_available_in_date_order_with_original_links(self):
        for day in (22, 20, 21):
            run = self.publish(day)
            self.assertEqual(self.history.read(run.id).status, "published")
        self.assertEqual(sorted(self.storage.objects), [
            f"/storage/v1/object/cadence-briefs/daily/2026-12-{day}.md"
            for day in (20, 21, 22)
        ])
        self.assertEqual(list(self.storage.objects.values()), [BRIEF] * 3)

    def test_retry_after_lost_upload_response_reconciles_without_second_upload(self):
        original = self.storage.request

        def interrupted(method, path, body=None):
            original(method, path, body)
            raise TimeoutError()

        self.storage.request = interrupted
        with self.assertRaises(TimeoutError):
            self.publish()
        self.storage.request = original
        run = self.publish()
        self.assertEqual((run.status, run.delivery_attempts), ("published", 1))
        self.assertEqual(self.publish(), run)
        self.assertEqual(self.history.failures, [(run.id, 1, "TimeoutError")])

    def test_same_date_cannot_be_rebound_to_changed_content(self):
        self.publish()
        with self.assertRaisesRegex(ValueError, "different"):
            self.publish(content=BRIEF + b"changed")

    def test_hidden_object_does_not_trigger_another_upload(self):
        original = self.storage.request
        self.storage.request = mock.Mock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            self.publish()
        self.storage.request = original
        with self.assertRaises(UncertainDelivery):
            self.publish()
        self.assertEqual(self.storage.objects, {})

    def test_success_response_requires_matching_readback(self):
        self.storage.request = mock.Mock(side_effect=[(200, b"{}"), (200, b"other")])
        with self.assertRaises(UncertainDelivery):
            self.publish()

    def test_rejects_non_brief_before_claim_or_upload(self):
        with self.assertRaises(ValueError):
            self.publish(content=b"PRIVATE_KEY=example")
        self.assertEqual(self.history.runs, {})
        self.assertEqual(self.storage.objects, {})

    def test_storage_uses_fixed_https_host_and_create_only_permissions(self):
        from cadence.notes import SupabaseStorage
        with self.assertRaises(ValueError):
            SupabaseStorage("example.org/", "sb_publishable_test", "token")
        with mock.patch("http.client.HTTPSConnection") as connect:
            connection = connect.return_value
            response = connection.getresponse.return_value
            response.status = 200
            response.read.return_value = BRIEF
            storage = SupabaseStorage("example", "sb_publishable_test", "token")
            publish_brief(self.history, storage, date(2026, 12, 20),
                          BRIEF, datetime(2026, 12, 23, tzinfo=timezone.utc))
            self.assertEqual(connect.call_args.args[0], "example.supabase.co")
            upload, download = connection.request.call_args_list
            self.assertEqual(upload.kwargs["headers"]["x-upsert"], "false")
            self.assertEqual(download.kwargs["headers"]["Authorization"], "Bearer token")
            self.assertEqual(download.args[1],
                             "/storage/v1/object/authenticated/cadence-briefs/daily/2026-12-20.md")

    def test_cli_requires_configuration_before_publication(self):
        from cadence.notes import main
        with mock.patch.dict("os.environ", {}, clear=True):
            with mock.patch("sys.stderr") as error:
                self.assertEqual(main(["saved.md", "--date", "2026-12-20"]), 1)
                self.assertIn("CADENCE_", str(error.write.call_args_list))

    def test_confirmed_absence_allows_create_only_recovery_but_never_replaces_content(self):
        request = self.storage.request
        self.storage.request = mock.Mock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            self.publish()
        self.storage.request = request
        run = publish_brief(self.history, self.storage, date(2026, 12, 20), BRIEF,
                            datetime(2026, 12, 23, tzinfo=timezone.utc), confirmed_absent=True)
        self.assertEqual((run.status, run.delivery_attempts), ("published", 2))
