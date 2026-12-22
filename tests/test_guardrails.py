import json

from tests.support import CliTest, reply, sample


class GuardrailsTest(CliTest):
    def test_invalid_json_retries_once_without_echoing_the_response(self):
        calls = []

        def generate(provider, request, audit):
            calls.append(request)
            audit.check(json.dumps(request))
            if len(calls) == 1:
                return "private response"
            return json.dumps(reply(request))

        code, out, err = self.run_cli(sample(), {"fake": generate})
        self.assertEqual(code, 0, err)
        first, retry = calls
        feedback = retry.pop("validation_feedback")
        self.assertEqual(first, retry)
        self.assertEqual(feedback["code"], "invalid_json")
        self.assertIn("expected", feedback)
        self.assertNotIn("private response", str(calls) + err + out)
        self.assertEqual(out.count("### ["), 5)

    def test_rejects_nonstandard_or_ambiguous_model_json(self):
        for kind in ("duplicates", "markdown", "prose", "multiple", "nan", "lone_surrogate"):
            with self.subTest(kind=kind):
                calls = []

                def generate(provider, request, audit):
                    audit.check(json.dumps(request))
                    calls.append(request)
                    raw = json.dumps(reply(request))
                    return {
                        "duplicates": '{"stories":[],' + raw[1:],
                        "markdown": "```json\n" + raw + "\n```",
                        "prose": "Response: " + raw,
                        "multiple": raw + raw,
                        "nan": raw.replace('"The finding."', 'NaN'),
                        "lone_surrogate": raw.replace("Evidence.", r"Bad\ud800"),
                    }[kind]

                code, out, err = self.run_cli(sample(), {"fake": generate})
                self.assertNotEqual(code, 0)
                self.assertFalse(out)
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[1]["validation_feedback"]["code"], "invalid_json")

    def test_invalid_settings_on_either_provider_stop_before_submission(self):
        for key, value in [("corrective_retries", -1), ("corrective_retries", True),
                           ("max_input_bytes", 0), ("max_input_bytes", "1234"),
                           ("structured_output", "prefer"), ("num_ctx", 0)]:
            with self.subTest(key=key, value=value):
                data = sample()
                data["providers"].append(dict(data["providers"][0], model="last"))
                settings = data["workflow"] if key == "corrective_retries" else data["providers"][1]
                if key == "num_ctx":
                    settings["kind"] = "ollama"
                settings[key] = value
                adapters = {k: lambda *_: self.fail("sent") for k in ("fake", "ollama")}
                code, out, err = self.run_cli(data, adapters)
                self.assertNotEqual(code, 0)
                self.assertFalse(out)
                self.assertIn(key, err)

    def test_configured_retries_share_one_allowance_and_report_total_usage(self):
        data = sample()
        data["workflow"]["corrective_retries"] = 2
        submitted = []

        def generate(provider, request, audit):
            audit.check(json.dumps(request))
            audit.usage(500, 15)
            submitted.append(request)
            if len(submitted) == 1:
                return "bad"
            if len(submitted) == 2:
                return {"stories": []}
            return reply(request)

        code, out, err = self.run_cli(data, {"fake": generate})
        self.assertEqual(code, 0, err)
        attempt, = json.loads((self.output / "review.json").read_text())["attempts"]
        self.assertEqual(len(submitted), 3)
        self.assertEqual(attempt["usage"], {"input_tokens": 1500, "output_tokens": 45})
        self.assertEqual([c["number"] for c in attempt["calls"]], [1, 2, 3])
        self.assertEqual(submitted[2]["validation_feedback"]["code"], "story_count")

    def test_prompt_schema_and_retry_feedback_fit_the_configured_byte_limit(self):
        data = sample()
        provider = data["providers"][0]
        provider.update(structured_output="prompt", max_input_bytes=5000)
        data["listings"][0]["pages"][0]["articles"][0]["body"] = "detail " * 1200
        sizes = []

        def generate(provider, request, audit):
            raw = json.dumps(request, ensure_ascii=False).encode()
            sizes.append(len(raw))
            audit.check(raw)
            if "validation_feedback" not in request:
                return "not JSON"
            self.assertIn("complete", request["validation_feedback"]["instruction"])
            return reply(request)

        code, out, err = self.run_cli(data, {"fake": generate})
        self.assertEqual(code, 0, err)
        self.assertGreater(len(sizes), 2)
        self.assertLessEqual(max(sizes), 5000)

    def test_exhausted_workflow_call_budget_stops_corrective_retry(self):
        data = sample()
        data["workflow"]["max_model_calls"] = 1
        submitted = []

        def generate(provider, request, audit):
            audit.check(json.dumps(request))
            submitted.append(request)
            return "unparseable"

        code, out, err = self.run_cli(data, {"fake": generate})
        self.assertNotEqual(code, 0)
        self.assertFalse(out)
        self.assertEqual(len(submitted), 1)
        self.assertIn("budget", err)

    def test_adapter_cannot_change_a_number_to_a_boolean_before_submitting(self):
        data = sample()
        data["workflow"]["count"] = 1

        def generate(provider, request, audit):
            audit.check(json.dumps({**request, "count": True}))
            return reply(request)

        code, out, err = self.run_cli(data, {"fake": generate})
        self.assertNotEqual(code, 0)
        self.assertIn("submission", err)
        self.assertFalse(out)

    def test_incompatible_second_provider_blocks_both_submissions(self):
        for settings in [
            {"kind": "ollama", "model": "demo:cloud"},
            {"kind": "ollama", "model": "demo", "endpoint": "https://example.org"},
            {"kind": "codex", "model": "demo", "endpoint": "https://example.org"},
            {"kind": "codex", "model": "demo", "num_ctx": 8192},
            {"kind": "fake", "model": "unknown"},
        ]:
            with self.subTest(settings=settings):
                data = sample()
                data["providers"].append(dict(settings, authorized=True))
                adapters = {k: lambda *_: self.fail("sent") for k in ("fake", "ollama", "codex")}
                code, out, err = self.run_cli(data, adapters)
                self.assertNotEqual(code, 0)
                self.assertFalse(out)
                self.assertIn("inconclusive", err)

    def test_unsupported_provider_key_is_redacted_and_identified_as_input(self):
        data = sample()
        data["providers"][0]["private-field"] = "private-value"
        code, _, err = self.run_cli(data)
        self.assertNotEqual(code, 0)
        self.assertIn("Invalid input provider", err)
        self.assertNotIn("private", err)
