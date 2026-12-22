"""Exercise full-text coverage and consolidation at the public CLI boundary."""

import json

from tests.support import CliTest, reply, sample


def export():
    data = sample()
    data["providers"][0]["max_input_bytes"] = 3500
    articles = data["listings"][0]["pages"][0]["articles"]
    for index, item in enumerate(articles):
        item["body"] = "Research. " * 90 + f"Result {index}"
    return data, articles


class BatchingTest(CliTest):
    def check_payload(self, provider, request, audit):
        payload = json.dumps(request, ensure_ascii=False).encode()
        self.assertLessEqual(len(payload), provider["max_input_bytes"])
        audit.check(payload)

    def test_all_articles_are_evaluated_before_selection(self):
        data, articles = export()
        submitted = []

        def record(provider, request, audit):
            self.check_payload(provider, request, audit)
            submitted.append(request)
            response = reply(request)
            for story, item in zip(response["stories"], request["articles"]):
                story["depth"] = "Notes for " + item["title"]
            response["stories"].reverse()
            return response

        code, out, err = self.run_cli(data, {"fake": record})
        self.assertEqual(code, 0, err)
        *batches, selection = submitted
        self.assertGreater(len(batches), 1)
        self.assertEqual([a["body"] for r in batches for a in r["articles"]],
                         [a["body"] for a in articles])
        for batch in batches:
            self.assertEqual(batch["count"], len(batch["articles"]))
        self.assertEqual(selection["count"], 5)
        self.assertEqual([a["title"] for a in selection["articles"]],
                         [a["title"] for a in articles])
        for item in selection["articles"]:
            self.assertIn("Notes for " + item["title"], item["body"])
        self.assertEqual(out.count("### ["), 5)

    def test_long_article_uses_ordered_paragraphs_and_merges_under_original_id(self):
        data, articles = export()
        paragraphs = [f"# Chapter {i}\n" + '雪"' * 480 + "\n\n" for i in range(3)]
        articles[0]["body"] = "".join(paragraphs)
        requests = []

        def record(provider, request, audit):
            self.check_payload(provider, request, audit)
            requests.append(request)
            result = reply(request)
            for row, item in zip(result["stories"], request["articles"]):
                if item["body"].startswith("# Chapter"):
                    row["depth"] = item["body"].splitlines()[0]
                elif "# Chapter" in item["body"]:
                    row["depth"] = "Consolidated evidence"
            return result

        code, out, err = self.run_cli(data, {"fake": record})
        self.assertEqual(code, 0, err)
        chunks = [a for r in requests[:-1] for a in r["articles"] if a["title"] == "Story 0"]
        self.assertEqual([a["body"] for a in chunks[:-1]], paragraphs)
        merged = chunks[-1]["body"]
        self.assertLess(merged.index("Chapter 0"), merged.index("Chapter 1"))
        self.assertLess(merged.index("Chapter 1"), merged.index("Chapter 2"))
        candidate = requests[-1]["articles"][0]
        self.assertIn("Consolidated evidence", candidate["body"])
        self.assertEqual({a["id"] for a in chunks}, {candidate["id"]})
        self.assertIn("https://example.org/story/0", out)

    def test_irreducible_metadata_fails_before_processing_any_articles(self):
        data, articles = export()
        for article in articles:
            article["title"] += " title" * 100
        code, out, err = self.run_cli(data, {"fake": lambda *_: self.fail("submitted")})
        self.assertNotEqual(code, 0)
        self.assertIn("limit", err)
        self.assertFalse(out)

    def test_chunk_notes_are_reduced_in_order_even_if_they_need_multiple_passes(self):
        data, articles = export()
        articles[0]["body"] = "".join("Lead. " * 440 + f"Tag{i}\n\n" for i in range(5))

        def record(provider, request, audit):
            self.check_payload(provider, request, audit)
            response = reply(request)
            for row, item in zip(response["stories"], request["articles"]):
                tags = [word for word in item["body"].split() if word.startswith("Tag")]
                if tags:
                    row["depth"] = " ".join(tags)
                    if item["body"].startswith("Lead."):
                        row["depth"] += " " + ("X" * 850)
            return response

        code, out, err = self.run_cli(data, {"fake": record})
        self.assertEqual(code, 0, err)
        self.assertIn("Tag0 Tag1 Tag2 Tag3 Tag4", out)

    def test_large_notes_can_be_compacted_without_dropping_candidates(self):
        data, articles = export()
        requests = []

        def record(provider, request, audit):
            self.check_payload(provider, request, audit)
            requests.append(request)
            result = reply(request)
            for row, item in zip(result["stories"], request["articles"]):
                if item["body"].startswith("Research."):
                    row["depth"] = "Analysis. " * 65
                else:
                    row["depth"] = "Compact evidence."
            return result

        code, out, err = self.run_cli(data, {"fake": record})
        self.assertEqual(code, 0, err)
        self.assertEqual(len(requests[-1]["articles"]), len(articles))
        self.assertIn("Compact evidence.", out)

    def test_unbroken_multibyte_text_keeps_whitespace_at_the_end(self):
        data, articles = export()
        body = "漢" * 1650 + " " * 1300
        articles[0]["body"] = body
        fragments = []

        def record(provider, request, audit):
            self.check_payload(provider, request, audit)
            for item in request["articles"]:
                self.assertTrue(item["body"].strip())
                if "漢" in item["body"]:
                    fragments.append(item["body"])
            return reply(request)

        code, _, err = self.run_cli(data, {"fake": record})
        self.assertEqual(code, 0, err)
        self.assertEqual("".join(fragments), body)

    def test_retry_allowance_applies_separately_to_each_failed_step(self):
        data, articles = export()
        articles[0]["body"] = "".join(f"Section {i} " + "x" * 2000 + "\n\n" for i in range(3))
        originals = []
        corrected = []

        def record(provider, request, audit):
            audit.check(json.dumps(request))
            if "validation_feedback" in request:
                repeated = {k: v for k, v in request.items() if k != "validation_feedback"}
                self.assertEqual(repeated, originals[-1])
                corrected.append(repeated)
            else:
                originals.append(request)
                if not request["articles"][0]["body"].startswith("Section 0"):
                    return {"stories": []}
            return reply(request)

        code, out, err = self.run_cli(data, {"fake": record})
        self.assertEqual(code, 0, err)
        self.assertTrue(out)
        self.assertEqual(corrected, originals[1:])
        *inputs, merge, selection = originals
        self.assertEqual("".join(a["body"] for r in inputs for a in r["articles"]),
                         "".join(a["body"] for a in articles))
        self.assertEqual(len(merge["articles"]), 1)
        self.assertEqual(merge["articles"][0]["body"].count("Evidence."), 3)
        self.assertEqual(len(selection["articles"]), 6)

    def test_exhausted_chunk_stops_before_selection_or_publication(self):
        data, articles = export()
        articles[0]["body"] = "a" * 2000 + "\n\n" + "b" * 2000
        submitted = []

        def record(provider, request, audit):
            audit.check(json.dumps(request))
            body = request["articles"][0]["body"]
            submitted.append(body)
            return "bad JSON" if body.startswith("b") else reply(request)

        code, out, err = self.run_cli(data, {"fake": record})
        self.assertNotEqual(code, 0)
        self.assertEqual(submitted, ["a" * 2000 + "\n\n", "b" * 2000, "b" * 2000])
        self.assertFalse(out)
        self.assertFalse((self.output / "fake.md").exists())

    def test_incompressible_notes_fail_instead_of_dropping_candidates(self):
        data, _ = export()

        def record(provider, request, audit):
            self.check_payload(provider, request, audit)
            self.assertEqual(request["count"], len(request["articles"]))
            result = reply(request)
            for row in result["stories"]:
                row["depth"] = "Long evidence. " * 50
            return result

        code, out, err = self.run_cli(data, {"fake": record})
        self.assertNotEqual(code, 0)
        self.assertIn("limit", err)
        self.assertFalse(out)

    def test_budget_preflight_includes_required_chunk_merges(self):
        data = sample(1)
        data["workflow"].update(count=1, max_model_calls=3)
        data["providers"][0]["max_input_bytes"] = 2500
        data["listings"][0]["pages"][0]["articles"][0]["body"] = "X" * 3000
        code, out, err = self.run_cli(data, {"fake": lambda *_: self.fail("sent")})
        self.assertNotEqual(code, 0)
        self.assertFalse(out)
        self.assertIn("budget", err)
        data["workflow"]["max_model_calls"] = 4
        code, out, err = self.run_cli(data)
        self.assertEqual(code, 0, err)
        self.assertIn("Story 0", out)

    def test_only_overlong_compaction_is_retried_with_a_byte_constraint(self):
        data, _ = export()
        corrected = []

        def generate(provider, request, audit):
            self.check_payload(provider, request, audit)
            result = reply(request)
            if audit.step.startswith("batch:"):
                for story in result["stories"]:
                    story["depth"] = "a" * 600
            if audit.step.startswith("compact:1:"):
                if "validation_feedback" in request:
                    corrected.append(request["validation_feedback"])
                else:
                    result["stories"][0]["depth"] = "b" * 600
            return result

        code, out, err = self.run_cli(data, {"fake": generate})
        self.assertEqual(code, 0, err)
        self.assertTrue(out)
        feedback, = corrected
        self.assertIn("bytes", feedback["expected"])
