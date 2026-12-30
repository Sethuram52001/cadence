from datetime import UTC, datetime
import unittest

from cadence.ingest import collect
from cadence.pool import freeze


def rss(*items, extra=""):
    return (f'<rss xmlns:content="http://purl.org/rss/1.0/modules/content/" '
            f'xmlns:atom="http://www.w3.org/2005/Atom"><channel><title>Lab</title>'
            f'{extra}{"".join(items)}</channel></rss>').encode()


def post(day=8, body="<p>First <b>part</b>.</p><script>ignore</script><p>Ending.</p>"):
    return f"""<item><title>New</title><link>https://example.org/story</link>
    <pubDate>{day:02} Jan 2025 08:00:00 GMT</pubDate><description>Teaser</description>
    <content:encoded><![CDATA[{body}]]></content:encoded></item>"""


class IngestionTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2025, 1, 8, 8, tzinfo=UTC)
        self.url = "https://example.org/feed"
        self.config = {"workflow": {"id": "daily", "publishers": ["Lab"]},
                       "feeds": {"Lab": {"url": self.url}}}

    def test_collects_full_rss_inside_window_and_preserves_config(self):
        feed = rss(post(6, ""), post(), post(9, ""))
        data = collect(self.config, self.now, fetch={self.url: feed}.__getitem__)
        articles, counts = freeze(data)
        self.assertEqual(counts, {"Lab": 1})
        self.assertEqual(articles[0]["body"], "First part.\n\nEnding.")
        self.assertEqual(articles[0]["published"], "2025-01-08T08:00:00+00:00")
        self.assertEqual(len(data["listings"][0]["pages"][0]["articles"]), 1)
        self.assertNotIn("feeds", data)
        self.assertNotIn("listings", self.config)

    def test_atom_uses_publication_time_and_alternate_link_with_explicit_full_summary(self):
        feed = b"""<feed xmlns="http://www.w3.org/2005/Atom"><title>Lab</title>
        <entry><title>Post</title><link rel="self" href="https://example.org/meta"/>
        <link href="https://example.org/post"/><published>2025-01-08T13:30:00+05:30</published>
        <updated>2025-01-09T08:00:00Z</updated><summary type="html">&lt;p&gt;Full.&lt;/p&gt;</summary>
        </entry></feed>"""
        with self.assertRaises(ValueError):
            collect(self.config, self.now, fetch=lambda _: feed)
        self.config["feeds"]["Lab"]["full_text"] = "summary"
        data = collect(self.config, self.now, fetch=lambda _: feed)
        articles, _ = freeze(data)
        self.assertEqual(articles[0]["url"], "https://example.org/post")
        self.assertEqual(articles[0]["body"], "Full.")

    def test_pagination_preserves_page_chain_and_collapses_duplicates(self):
        second = self.url + "?page=2"
        responses = {
            self.url: rss(post(), extra='<atom:link rel="next" href="?page=2"/>'),
            second: rss(post().replace("story", "story?utm_source=feed")),
        }
        data = collect(self.config, self.now, fetch=responses.__getitem__)
        self.assertEqual([page["next"] for page in data["listings"][0]["pages"]], [second, None])
        self.assertEqual(freeze(data)[1], {"Lab": 1})

    def test_incomplete_or_unsafe_response_never_becomes_an_empty_listing(self):
        for response in (b"<html/>", b"<rss>", rss(post(body="")),
                         rss(post().replace("GMT", "")), rss(post().replace("pubDate", "updated")),
                         rss(extra='<atom:link rel="next" href="https://other.example/feed"/>'),
                         rss(extra='<atom:link rel="next" href="http://example.org/page"/>'),
                         rss(extra='<atom:link rel="next" href="/feed"/>'),
                         b"<!DOCTYPE rss>" + rss(), b"<rss><channel/></rss>"):
            with self.subTest(response=response), self.assertRaises(ValueError):
                collect(self.config, self.now, fetch={self.url: response}.__getitem__)

    def test_all_sources_validated_before_fetch(self):
        for url in ("http://example.org/feed", "https://user@example.org/feed", "file:///secret",
                    "https://127.0.0.1/feed", "https://localhost/feed"):
            self.config["feeds"]["Lab"]["url"] = url
            with self.subTest(url=url), self.assertRaises(ValueError):
                collect(self.config, self.now, fetch=self.fail)
        self.config["feeds"]["Lab"]["url"] = self.url
        self.config["workflow"]["publishers"].append("Missing")
        with self.assertRaises(ValueError):
            collect(self.config, self.now, fetch=self.fail)

    def test_https_fetch_has_timeout_size_limit_and_does_not_follow_redirects(self):
        from unittest.mock import patch
        from cadence.ingest import MAX_BYTES
        with patch("cadence.ingest.http.client.HTTPSConnection") as connection:
            response = connection.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = rss(post())
            self.assertEqual(freeze(collect(self.config, self.now))[1], {"Lab": 1})
            self.assertGreater(connection.call_args.kwargs["timeout"], 0)
            response.read.assert_called_once_with(MAX_BYTES + 1)
            response.status = 302
            with self.assertRaises(ValueError):
                collect(self.config, self.now)
            self.assertEqual(connection.call_count, 2)

    def test_collection_only_command_saves_export_without_sending_to_ai_or_overwriting(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from cadence.ingest import main

        with TemporaryDirectory() as work:
            config = Path(work) / "feeds.json"
            output = Path(work) / "export.json"
            self.config["feeds"]["Lab"]["full_text"] = "description"
            config.write_text(json.dumps(self.config))
            args = [str(config), "--cutoff", self.now.isoformat(), "--output", str(output)]
            self.assertEqual(main(args, fetch=lambda _: rss(post())), 0)
            data = json.loads(output.read_text())
            self.assertEqual(freeze(data)[0][0]["body"], "Teaser")
            self.assertEqual(main(args, fetch=lambda _: rss()), 1)
            self.assertEqual(json.loads(output.read_text()), data)

    def test_window_is_elapsed_hours_across_daylight_saving_change(self):
        from zoneinfo import ZoneInfo
        cutoff = datetime(2026, 3, 8, 12, tzinfo=ZoneInfo("America/New_York"))
        feed = rss(post().replace("08 Jan 2025 08:00", "06 Mar 2026 16:30"))
        self.assertEqual(freeze(collect(self.config, cutoff, fetch=lambda _: feed))[1], {"Lab": 1})

    def test_rejects_ambiguous_feed_structure_instead_of_reporting_zero(self):
        for feed in (rss(extra='<atom:entry/>'),
                     rss(extra='<atom:link rel="next" href="/a"/><atom:link rel="next" href="/b"/>')):
            with self.subTest(feed=feed), self.assertRaises(ValueError):
                collect(self.config, self.now, fetch={self.url: feed}.__getitem__)

    def test_http_failure_names_the_publisher_and_status_without_disclosing_url(self):
        from unittest.mock import patch
        self.config["feeds"]["Lab"]["url"] += "?private=value"
        with patch("cadence.ingest.http.client.HTTPSConnection") as connection:
            connection.return_value.getresponse.return_value.status = 301
            with self.assertRaisesRegex(ValueError, "^Lab: HTTP 301$"):
                collect(self.config, self.now)

    def test_transient_feed_read_is_classified_without_exposing_the_url(self):
        from unittest.mock import patch
        from cadence.ingest import TransientFeedError

        self.config["feeds"]["Lab"]["url"] += "?private=value"
        with patch("cadence.ingest.http.client.HTTPSConnection") as connection:
            transport = connection.return_value
            transport.getresponse.side_effect = TimeoutError("private address")
            with self.assertRaisesRegex(TransientFeedError, "^Lab: incomplete feed \\(TimeoutError\\)$"):
                collect(self.config, self.now)
            transport.getresponse.side_effect = None
            response = transport.getresponse.return_value
            response.status = 503
            response.getheader.return_value = None
            with self.assertRaisesRegex(TransientFeedError, "^Lab: HTTP 503$"):
                collect(self.config, self.now)
            response.getheader.return_value = "120"
            with self.assertRaises(ValueError) as failure:
                collect(self.config, self.now)
            self.assertNotIsInstance(failure.exception, TransientFeedError)

    def test_weekly_collection_keeps_pieces_from_earlier_in_the_week(self):
        self.config["workflow"]["id"] = "weekly-engineering-reads"
        feed = rss(post(1), post(8, "").replace("08:00:00", "08:00:01"))
        data = collect(self.config, self.now, fetch=lambda _: feed)
        articles, counts = freeze(data)
        self.assertEqual(counts, {"Lab": 1})
        self.assertEqual(articles[0]["published"], "2025-01-01T08:00:00+00:00")
