import json
from copy import deepcopy
from hashlib import sha256

from tests.support import CliTest, reply, sample


def comparison(n=12):
    data = sample(n)
    data["providers"].append({"kind": "fake", "model": "last", "authorized": True})
    for i in range(7):
        publisher = f"Lab {i}"
        listing = f"https://example.org/news/{i}"
        data["workflow"]["publishers"].append(publisher)
        data["listings"].append({"publisher": publisher, "first": listing,
                                 "pages": [{"url": listing, "next": None, "articles": []}]})
    return data


class ComparisonTest(CliTest):
    def review(self):
        return json.loads((self.output / "review.json").read_text())

    def test_independent_choices_have_identical_inputs_in_either_order(self):
        data = comparison()
        submitted = []

        def record(provider, request, audit):
            audit.check(json.dumps(request))
            submitted.append(deepcopy(request))
            if provider["model"] == "last":
                request = dict(request, articles=request["articles"][::-1])
            return reply(request)

        earlier = sample()
        self.run_cli(earlier, {"fake": record})
        prior_id = submitted.pop()["articles"][0]["id"]
        data["previous"] = {"workflow_id": "daily", "ids": [prior_id]}
        for _ in range(2):
            code, out, err = self.run_cli(data, {"fake": record})
            self.assertEqual(code, 0, err)
            self.assertEqual(len(submitted), 2)
            self.assertEqual(submitted[0], submitted[1])
            self.assertNotIn(prior_id, str(submitted))
            review = self.review()
            self.assertEqual(review["status"], "ready for review")
            self.assertEqual(review["shared_ids"], [])
            self.assertEqual(len(review["coverage"]), 8)
            self.assertEqual(len(review["attempts"]), 2)
            self.assertEqual(out, "".join((self.output / a["file"]).read_text()
                                         for a in review["attempts"]))
            articles = submitted[0]["articles"]
            self.assertEqual(len(articles), 11)
            for attempt in review["attempts"]:
                self.assertEqual(len(attempt["unique_ids"]), 5)
                self.assertEqual(attempt["body_sha256"], {
                    a["id"]: sha256(a["body"].encode()).hexdigest() for a in articles
                })
                self.assertEqual(attempt["usage"], "unknown")
                self.assertIsNone(attempt["reading_seconds"])
            self.assertNotIn("Finding 1.", str(review))
            submitted.clear()
            data["providers"].reverse()

    def test_too_few_or_incomplete_candidates_prevent_both_submissions(self):
        missing = comparison()
        missing["listings"].pop()
        for data in (comparison(5), comparison(4), missing):
            code, out, err = self.run_cli(data, {"fake": lambda *_: self.fail("submitted")})
            self.assertNotEqual(code, 0)
            self.assertFalse(out)
            self.assertIn("inconclusive", err)
            self.assertEqual(self.review()["status"], "inconclusive")
            self.assertTrue(self.review()["reason"])

    def test_failed_or_altered_input_preserves_only_the_good_result(self):
        for failure in ("changed", "timeout"):
            def faulty(provider, request, audit):
                audit.check(json.dumps(request))
                if provider["model"] == "first":
                    if failure == "timeout":
                        raise TimeoutError()
                    request["articles"][-1]["body"] = "Altered"
                else:
                    self.assertNotIn("Altered", str(request))
                return reply(request)

            code, out, err = self.run_cli(comparison(), {"fake": faulty})
            self.assertNotEqual(code, 0)
            review = self.review()
            self.assertEqual(review["status"], "inconclusive")
            self.assertEqual(out, (self.output / "2-fake.md").read_text())
            self.assertNotIn("file", review["attempts"][0])
            self.assertIn("error", review["attempts"][0])
            self.assertNotIn("shared_ids", review)

    def test_builtin_fakes_show_shared_and_unique_choices(self):
        code, out, err = self.run_cli(comparison(6))
        self.assertEqual(code, 0, err)
        review = self.review()
        self.assertEqual(len(review["shared_ids"]), 4)
        self.assertEqual(out.count("Story 0"), 2)
        self.assertEqual(out.count("Story 1"), 4)
        self.assertEqual(out.count("Story 5"), 2)

    def test_missing_transport_evidence_cannot_count_as_full_coverage(self):
        def drops_last(provider, request, audit):
            subset = dict(request, articles=request["articles"][:-1])
            audit.check(json.dumps(subset))
            return reply(subset)

        def no_evidence(provider, request, audit):
            return reply(request)

        for generate in (drops_last, no_evidence):
            code, out, err = self.run_cli(comparison(), {"fake": generate})
            self.assertNotEqual(code, 0)
            self.assertEqual(out, "")
            self.assertEqual(self.review()["status"], "inconclusive")

    def test_review_maps_ids_to_selected_and_omitted_sources_without_bodies(self):
        code, _, err = self.run_cli(comparison(6))
        self.assertEqual(code, 0, err)
        review = self.review()
        first, second = review["attempts"]
        exclusive = review["sources"][first["unique_ids"][0]]
        self.assertEqual(exclusive, {"title": "Story 0", "url": "https://example.org/story/0"})
        self.assertNotIn(first["unique_ids"][0], second["selected_ids"])
        self.assertNotIn("Evidence 0", str(review))
