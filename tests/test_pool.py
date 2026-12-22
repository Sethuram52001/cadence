import json

from tests.support import CliTest, reply, sample


class ArticlePoolTest(CliTest):
    def submit(self, data):
        submitted = []

        def record(provider, request, audit):
            audit.check(json.dumps(request))
            submitted.extend(request["articles"])
            return reply(request)

        code, _, diagnostics = self.run_cli(data, {"fake": record})
        self.assertEqual(code, 0, diagnostics)
        return submitted, diagnostics

    def test_publication_window_uses_exact_instants(self):
        data = sample(8)
        items = data["listings"][0]["pages"][0]["articles"]
        items[0]["published"] = "2025-01-06T08:00:00Z"
        items[1]["published"] = "2025-01-06T13:31:00+05:30"
        items[2]["published"] = "2025-01-08T00:00:00-08:00"
        items[3]["published"] = "2025-01-08T08:01:00Z"
        items[4]["published"] = "2025-01-06T08:00:00.1Z"
        articles, _ = self.submit(data)
        self.assertEqual([a["title"] for a in articles],
                         ["Story 1", "Story 2", "Story 4", "Story 5", "Story 6", "Story 7"])

    def test_one_snapshot_covers_all_pages_of_the_configured_publishers_only(self):
        data = sample(32)
        pages = data["listings"][0]["pages"]
        pages[0]["next"] = "https://example.org/older"
        pages.append({"url": pages[0]["next"], "next": None,
                      "articles": [pages[0]["articles"].pop()]})
        for i in range(1, 9):
            publisher = f"Journal {i}"
            if i < 8:
                data["workflow"]["publishers"].append(publisher)
            listing = sample(0)["listings"][0]
            listing["publisher"] = publisher
            if i == 8:
                listing["pages"][0]["articles"] = [{
                    "url": "https://example.com/untrusted", "published": data["cutoff"],
                    "title": "Untrusted", "body": "Not approved."
                }]
            data["listings"].append(listing)
        first, diagnostics = self.submit(data)
        self.assertEqual([a["title"] for a in first], [f"Story {i}" for i in range(32)])
        self.assertEqual(json.loads(diagnostics.splitlines()[0])["coverage"],
                         {"Lab": 32, **{f"Journal {i}": 0 for i in range(1, 8)}})
        second, _ = self.submit(data)
        self.assertEqual(first, second)

    def assert_refused(self, data, reason):
        def unexpected(provider, request, audit):
            audit.check(json.dumps(request))
            self.fail("Provider received a request despite invalid coverage")

        code, _, diagnostics = self.run_cli(data, {"fake": unexpected})
        self.assertNotEqual(code, 0)
        self.assertIn(reason, diagnostics)

    def test_missing_or_duplicate_listing_is_not_an_empty_listing(self):
        data = sample()
        data["workflow"]["publishers"].append("Journal")
        self.assert_refused(data, "Journal")
        data["workflow"]["publishers"].pop()
        data["listings"].append(data["listings"][0])
        self.assert_refused(data, "Lab")

    def test_each_publisher_must_have_a_complete_page_chain(self):
        data = sample()
        page = data["listings"][0]["pages"][0]
        page["next"] = "https://example.org/missing"
        self.assert_refused(data, "Lab")
        del page["next"]
        self.assert_refused(data, "Lab")
        page["next"] = None
        page["url"] = "https://example.org/unexpected"
        self.assert_refused(data, "Lab")
        page["url"] = data["listings"][0]["first"]
        page["next"] = page["url"]
        data["listings"][0]["pages"].append(dict(page, next=None))
        self.assert_refused(data, "Lab")

    def test_unknown_publication_instant_and_missing_text_stop_collection(self):
        for field, invalid in [
            ("published", None), ("published", "2025-01-07T08:00"),
            ("published", "yesterday"), ("published", "2025-01-07T08:00+00:97"),
            ("published", "2025-01-07+01:00"),
            ("body", None), ("body", "   "), ("title", None),
        ]:
            with self.subTest(field=field, invalid=invalid):
                data = sample()
                item = data["listings"][0]["pages"][0]["articles"][1]
                if invalid is None:
                    del item[field]
                else:
                    item[field] = invalid
                self.assert_refused(data, f"Lab page 1 article 2: invalid {field}")

    def test_provider_receives_no_private_export_metadata(self):
        data = sample()
        data["listings"][0]["pages"][0]["articles"][0]["notes"] = "private"
        submitted, _ = self.submit(data)
        self.assertNotIn("notes", submitted[0])

    def test_invalid_or_private_links_never_reach_provider(self):
        for url in ("ftp://example.net", "/relative", "https://bad host/",
                    "https://name:pass@example.org/", "https://example.org/>",
                    "https://example.org:invalid/path"):
            with self.subTest(url=url):
                data = sample()
                data["listings"][0]["pages"][0]["articles"][0]["url"] = url
                self.assert_refused(data, "invalid url")

    def test_same_article_once_with_original_url_preserving_distinct_query_values(self):
        data = sample()
        items = data["listings"][0]["pages"][0]["articles"]
        items[0]["canonical_url"] = "https://example.org/main"
        items[1]["url"] = "https://example.org/read?id=1"
        items[2]["url"] = "https://example.org/read?id=2"
        items.extend([
            dict(items[0], url="https://example.com/copy"),
            dict(items[1], url="https://example.org/read?utm_source=mail&id=1#top")
        ])
        submitted, _ = self.submit(data)
        self.assertEqual([a["url"] for a in submitted], [a["url"] for a in items[:6]])

    def test_conflicting_copies_stop_selection(self):
        data = sample()
        items = data["listings"][0]["pages"][0]["articles"]
        items.append(dict(items[0], body="Different finding."))
        self.assert_refused(data, "conflicting")

    def test_only_previous_selections_for_this_workflow_are_removed(self):
        data = sample(11)
        items = data["listings"][0]["pages"][0]["articles"]
        for item in items:
            item["published"] = "2025-01-06T18:00:00Z"
        items[0]["title"] = "Release"
        data["cutoff"] = "2025-01-07T08:00:00Z"
        self.submit(data)
        report = json.loads((self.output / "review.json").read_text())
        selected = report["attempts"][0]["selected_ids"]
        data["previous"] = {"workflow_id": "daily", "ids": selected}
        data["cutoff"] = "2025-01-08T08:00:00Z"
        items[0]["url"] += "?utm_source=reader"
        items.extend([
            dict(items[0], title="Release recap", url="https://example.org/recap"),
            dict(items[0], title="Release benchmark", url="https://example.org/benchmark")
        ])
        wednesday, _ = self.submit(data)
        self.assertEqual([a["title"] for a in wednesday], [item["title"] for item in items[5:]])
        data["previous"]["workflow_id"] = "another"
        other, _ = self.submit(data)
        self.assertEqual([a["title"] for a in other], [item["title"] for item in items])

    def test_invalid_collections_fail_before_evaluation(self):
        data = sample()
        data["listings"][0]["pages"][0]["articles"] = {}
        self.assert_refused(data, "invalid articles")
        del data["listings"][0]["pages"][0]["articles"]
        self.assert_refused(data, "Lab page 1: invalid articles")
        data = sample()
        data["previous"] = {"workflow_id": "daily", "ids": "wrong format"}
        self.assert_refused(data, "invalid ids")
        data = sample()
        data["workflow"]["publishers"] = "Lab"
        self.assert_refused(data, "invalid publishers")
        data = sample()
        data["listings"][0]["pages"] = None
        self.assert_refused(data, "invalid pages")

    def test_malformed_previous_ids_cannot_silently_allow_repeats(self):
        data = sample()
        data["previous"] = {"workflow_id": "daily", "ids": ["broken"]}
        self.assert_refused(data, "invalid ids")

    def test_mixed_canonical_metadata_for_one_original_is_flagged(self):
        data = sample()
        articles = data["listings"][0]["pages"][0]["articles"]
        articles.append(dict(articles[0], canonical_url="https://example.org/canonical"))
        self.assert_refused(data, "conflicting")

    def test_cutoff_must_have_an_offset_even_when_articles_do_not(self):
        data = sample()
        data["cutoff"] = "2025-01-08T08:00:00"
        for article in data["listings"][0]["pages"][0]["articles"]:
            article["published"] = "2025-01-07T17:00:00.123"
        self.assert_refused(data, "invalid cutoff")
