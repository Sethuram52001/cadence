"""Check the brief's AI contract through the CLI and a recording provider."""

import json

from tests.support import CliTest, reply, sample


class BriefContractTest(CliTest):
    def test_invisible_article_text_prevents_submission(self):
        data = sample()
        data["listings"][0]["pages"][0]["articles"][-1]["body"] = "\n\u200b\0"
        code, out, err = self.run_cli(data, {"fake": lambda *_: self.fail("submitted")})
        self.assertNotEqual(code, 0)
        self.assertFalse(out)
        self.assertIn("body", err)

    def test_response_cannot_introduce_links_with_markup(self):
        for text in ('[Read][article]', '<a href="/relative">Read</a>',
                     '<img src="//example.net/pixel">', 'Visit //example.net/news'):
            with self.subTest(markup=text):
                def generate(provider, request, audit):
                    audit.check(json.dumps(request))
                    result = reply(request)
                    result["stories"][0]["depth"] = text
                    return result

                code, out, _ = self.run_cli(sample(), {"fake": generate})
                self.assertNotEqual(code, 0)
                self.assertFalse(out)
                self.assertFalse((self.output / "fake.md").exists())

    def test_offline_fake_produces_a_brief_from_large_inputs(self):
        data = sample()
        data["providers"][0]["max_input_bytes"] = 4096
        for item in data["listings"][0]["pages"][0]["articles"]:
            item["body"] = "Longer evidence. " * 120

        code, out, err = self.run_cli(data)
        self.assertEqual(code, 0, err)
        self.assertEqual(out.count("### ["), 5)
        self.assertNotIn("Longer evidence. " * 100, out)
        overview, details = out.split("## Details")
        self.assertNotIn("Synthetic evidence.", overview)
        self.assertIn("Synthetic evidence.", details)

    def test_prompt_only_provider_receives_a_closed_nested_response_contract(self):
        data = sample()
        data["providers"][0]["structured_output"] = "prompt"
        prompts = []

        def record(provider, request, audit):
            audit.check(json.dumps(request))
            prompts.append(request)
            return json.dumps(reply(request))

        code, out, err = self.run_cli(data, {"fake": record})
        self.assertEqual(code, 0, err)
        self.assertIn("The finding.", out)
        prompt, = prompts
        schema = prompt["output_schema"]
        self.assertIs(schema["additionalProperties"], False)
        self.assertEqual(schema["required"], ["stories"])
        story = schema["properties"]["stories"]["items"]
        if "$ref" in story:
            story = schema["$defs"][story["$ref"].split("/")[-1]]
        self.assertIs(story["additionalProperties"], False)
        self.assertCountEqual(story["required"], ["id", "overview", "depth"])

    def test_malformed_unicode_in_model_text_is_rejected_without_disclosure(self):
        def generate(provider, request, audit):
            audit.check(json.dumps(request))
            result = reply(request)
            result["stories"][0]["overview"] = "confidential response\ud800"
            return json.dumps(result)

        code, out, err = self.run_cli(sample(), {"fake": generate})
        self.assertNotEqual(code, 0)
        self.assertFalse(out)
        self.assertNotIn("confidential", err)
        self.assertNotIn("confidential", (self.output / "review.json").read_text())

    def test_strict_nested_story_rejects_extra_keys_and_incorrect_types(self):
        for change in ({"confidence_score": 0.91}, {"depth": True}, {"overview": 123}):
            with self.subTest(field=next(iter(change))):
                data = sample()
                data["workflow"]["corrective_retries"] = 0

                def generate(provider, request, audit):
                    audit.check(json.dumps(request))
                    result = reply(request)
                    result["stories"][2].update(change)
                    return json.dumps(result)

                code, out, err = self.run_cli(data, {"fake": generate})
                self.assertNotEqual(code, 0)
                self.assertIn("stories.2", err)
                self.assertFalse(out)
                self.assertFalse((self.output / "fake.md").exists())

    def test_duplicate_feedback_identifies_the_offending_story_and_requests_a_replacement(self):
        calls = []

        def generate(provider, request, audit):
            audit.check(json.dumps(request))
            calls.append(request)
            result = reply(request)
            if len(calls) == 1:
                result["stories"][1]["id"] = result["stories"][0]["id"]
                result["stories"][1]["depth"] = "Discarded details"
            return json.dumps(result)

        code, out, err = self.run_cli(sample(), {"fake": generate})
        self.assertEqual(code, 0, err)
        original, retry = calls
        self.assertEqual(original["articles"], retry["articles"])
        self.assertEqual(retry["validation_feedback"]["field"], "stories.1.id")
        self.assertEqual(retry["validation_feedback"]["code"], "duplicate_id")
        self.assertNotIn("Discarded details", out + err + str(retry))
        self.assertEqual(out.count("### ["), 5)
