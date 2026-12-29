import http.client
import json
from unittest.mock import Mock, patch

from tests.support import CliTest, reply, sample


class OllamaTest(CliTest):
    def setUp(self):
        super().setUp()
        self.data = sample()
        self.data["providers"] = [
            {"kind": "ollama", "model": "demo:4b", "authorized": True}
        ]
        self.sent = []
        self.overrides = {}
        self.statuses = {}
        self.cloud = {"disabled": True}
        self.model = {"details": {"format": "gguf"}, "model_info": {
            "general.architecture": "demo", "demo.context_length": 32768}}
        transport = patch("http.client.HTTPConnection")
        self.connection = transport.start()
        self.addCleanup(transport.stop)
        self.connection.return_value.request.side_effect = self.respond

    def respond(self, method, path, body=None, headers=None):
        data = json.loads(body) if body else None
        self.sent.append((method, path, data))
        if path == "/api/status":
            result = {"cloud": self.cloud}
        elif path == "/api/show":
            result = self.model
        elif path == "/api/generate":
            brief = reply(json.loads(data["prompt"]))
            result = {"model": "demo:4b", "done": True, "done_reason": "stop",
                      "response": json.dumps(brief), **self.overrides}
        else:
            self.fail(f"Unexpected Ollama route {path}")
        response = Mock(status=self.statuses.get(path, 200))
        response.read.return_value = json.dumps(result).encode()
        self.connection.return_value.getresponse.return_value = response

    def test_complete_local_request_and_matching_outputs(self):
        code, out, err = self.run_cli(self.data)
        self.assertEqual(code, 0, err)
        self.assertEqual((self.output / "ollama.md").read_bytes(), out.encode())
        self.assertEqual(out.count("The finding."), 5)
        self.assertEqual(self.connection.call_args.args[:2], ("127.0.0.1", 11434))
        method, path, payload = self.sent[-1]
        self.assertEqual((method, path), ("POST", "/api/generate"))
        self.assertEqual(payload["model"], "demo:4b")
        self.assertIn("stories", payload["format"]["properties"])
        request = json.loads(payload["prompt"])
        self.assertIn("impact", request["instructions"].lower())
        self.assertEqual(request["primary"], ["Engineering"])
        self.assertCountEqual([a["body"] for a in request["articles"]],
                              [f"Finding {i}. Evidence {i}." for i in range(6)])

    def test_external_endpoint_and_cloud_tag_rejected_before_connecting(self):
        for settings in ({"endpoint": "http://127.0.0.1@outside.test:11434"},
                         {"model": "demo:4b-cloud"}, {"model": "demo:cloud"}):
            with self.subTest(settings=settings):
                self.data["providers"][0] = dict(kind="ollama", authorized=True,
                                                model="demo:4b") | settings
                code, out, err = self.run_cli(self.data)
                self.assertNotEqual(code, 0)
                self.assertIn("local", err.lower())
                self.assertEqual(self.sent, [])

    def test_locality_checks_withhold_articles_from_unverified_models(self):
        for cloud, metadata in [
            ({"disabled": False}, self.model),
            ({}, self.model),
            (self.cloud, {"remote_host": "outside.test", **self.model}),
            (self.cloud, {"remote_model": "remote", **self.model}),
            (self.cloud, {}),
        ]:
            with self.subTest(cloud=cloud, model=metadata):
                self.cloud, self.model = cloud, metadata
                code, _, err = self.run_cli(self.data)
                self.assertNotEqual(code, 0)
                self.assertIn("local", err.lower())
                for _, path, data in self.sent:
                    self.assertIn(path, ("/api/status", "/api/show"))
                    self.assertIn(data, (None, {"model": "demo:4b"}))

    def test_context_must_be_known_and_fit_without_truncation(self):
        self.data["providers"][0]["num_ctx"] = 16384
        metadata = self.model["model_info"]
        for limit in (None, 8192):
            metadata["demo.context_length"] = limit
            code, out, err = self.run_cli(self.data)
            self.assertNotEqual(code, 0)
            self.assertIn("context", err.lower())
            self.assertNotIn("/api/generate", [path for _, path, _ in self.sent])

        metadata["demo.context_length"] = 32768
        code, _, err = self.run_cli(self.data)
        self.assertEqual(code, 0, err)
        payload = self.sent[-1][2]
        self.assertEqual(payload["options"]["num_ctx"], 16384)
        self.assertIs(payload["truncate"], False)
        self.assertIs(payload["shift"], False)

    def test_incomplete_or_untrusted_generation_cannot_produce_a_brief(self):
        for self.overrides in ({"done": False}, {"done_reason": "length"},
                               {"truncated": True}, {"model": "unexpected"},
                               {"error": "secret"}, {"response": "secret"},
                               {"response": None}, {"response": "[]"}):
            with self.subTest(details=self.overrides):
                code, out, err = self.run_cli(self.data)
                self.assertNotEqual(code, 0)
                self.assertEqual(out, "")
                self.assertFalse((self.output / "ollama.md").exists())
                self.assertNotIn("secret", err)

    def test_reports_duration_and_provider_usage(self):
        self.overrides = {"prompt_eval_count": 272, "eval_count": 121}
        with patch("time.monotonic", side_effect=[10, 13]):
            code, _, err = self.run_cli(self.data)
        self.assertEqual(code, 0, err)
        metrics = next(json.loads(line) for line in err.splitlines() if "elapsed_seconds" in line)
        self.assertEqual(metrics["elapsed_seconds"], 3)
        self.assertEqual(metrics["usage"], {"input_tokens": 272, "output_tokens": 121})

    def test_model_unavailable_redirect_and_context_overflow_stop_at_error(self):
        for path, status in (("/api/status", 307), ("/api/show", 404), ("/api/generate", 413)):
            with self.subTest(path=path):
                self.statuses = {path: status}
                code, out, err = self.run_cli(self.data)
                self.assertNotEqual(code, 0)
                self.assertEqual(out, "")
                self.assertIn(str(status), err)
                self.assertEqual(self.sent[-1][1], path)

    def test_transport_errors_do_not_echo_private_content(self):
        for error in (ConnectionError("private"), http.client.BadStatusLine("private"),
                      TimeoutError("private")):
            with self.subTest(error=error):
                self.connection.return_value.getresponse.side_effect = error
                code, out, err = self.run_cli(self.data)
                self.assertNotEqual(code, 0)
                self.assertEqual(out, "")
                self.assertNotIn("private", err)

    def test_usage_survives_an_invalid_brief(self):
        self.overrides = {"prompt_eval_count": 320, "eval_count": 11, "response": "invalid"}
        code, _, err = self.run_cli(self.data)
        self.assertNotEqual(code, 0)
        metrics = json.loads(err.splitlines()[1])
        self.assertEqual(metrics["usage"], {"input_tokens": 320, "output_tokens": 11})

    @patch("sys.platform", "darwin")
    @patch("subprocess.check_output", side_effect=[b"1\n", b"2\n"])
    def test_mac_pressure_observations_are_separate_from_provider_usage(self, read_pressure):
        code, _, err = self.run_cli(self.data)
        self.assertEqual(code, 0, err)
        report = json.loads((self.output / "review.json").read_text())
        call, = report["attempts"][0]["calls"]
        self.assertEqual(call["mac_pressure_level"], {"before": 1, "after": 2})

    def test_prompt_json_omits_native_format(self):
        self.data["providers"][0]["structured_output"] = "prompt"
        code, _, err = self.run_cli(self.data)
        self.assertEqual(code, 0, err)
        payload = self.sent[-1][2]
        self.assertNotIn("format", payload)
        self.assertIn("stories", json.loads(payload["prompt"])["output_schema"]["properties"])

    def test_invalid_final_json_retries_once_without_echoing_it(self):
        self.overrides = {"response": "invalid private body"}
        code, _, err = self.run_cli(self.data)
        self.assertNotEqual(code, 0)
        prompts = [d["prompt"] for _, path, d in self.sent if path == "/api/generate"]
        self.assertEqual(len(prompts), 2)
        self.assertNotIn("invalid private body", prompts[-1] + err)
        self.assertEqual(json.loads(prompts[0])["articles"], json.loads(prompts[1])["articles"])

    def test_ambiguous_cloud_state_blocks_model_input(self):
        self.connection.return_value.request.side_effect = None
        response = Mock(status=200)
        response.read.return_value = b'{"cloud":{"disabled":false,"disabled":true}}'
        self.connection.return_value.getresponse.return_value = response
        code, _, _ = self.run_cli(self.data)
        self.assertNotEqual(code, 0)
        self.connection.return_value.request.assert_called_once_with("GET", "/api/status")

    def test_context_setting_causes_automatic_batching(self):
        self.data["providers"][0]["num_ctx"] = 8192
        for item in self.data["listings"][0]["pages"][0]["articles"]:
            item["body"] = "Evidence " * 180
        code, out, err = self.run_cli(self.data)
        self.assertEqual(code, 0, err)
        prompts = [d["prompt"] for _, path, d in self.sent if path == "/api/generate"]
        self.assertGreater(len(prompts), 1)
        self.assertTrue(all(len(p.encode()) <= 4096 for p in prompts))

    def test_native_schema_batches_request_final_json_without_thinking(self):
        self.data["providers"][0]["num_ctx"] = 8192
        articles = self.data["listings"][0]["pages"][0]["articles"]
        for index, item in enumerate(articles):
            item["body"] = f"Evidence {index}. " * 125

        def respond(method, path, body=None, headers=None):
            self.overrides = {}
            if path == "/api/generate" and json.loads(body).get("think") is not False:
                self.overrides = {"response": "", "thinking": "Unfinished reasoning."}
            self.respond(method, path, body, headers)

        self.connection.return_value.request.side_effect = respond
        code, out, err = self.run_cli(self.data)
        self.assertEqual(code, 0, err)
        payloads = [data for _, path, data in self.sent if path == "/api/generate"]
        self.assertGreaterEqual(len(payloads), 3)
        self.assertTrue(all("stories" in p["format"]["properties"] for p in payloads))
        *batches, selection = [json.loads(p["prompt"]) for p in payloads]
        self.assertEqual([a["body"] for batch in batches for a in batch["articles"]],
                         [a["body"] for a in articles])
        self.assertEqual(selection["count"], 5)
        self.assertEqual(out.count("### ["), 5)

    def test_local_safetensors_model_can_generate(self):
        self.model["details"]["format"] = "safetensors"
        code, out, err = self.run_cli(self.data)
        self.assertEqual(code, 0, err)
        self.assertEqual(out.count("### ["), 5)

    def test_explicit_output_budget_overrides_model_default(self):
        self.data["providers"][0].update(num_ctx=16384, num_predict=4096)
        code, _, err = self.run_cli(self.data)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.sent[-1][2]["options"]["num_predict"], 4096)
