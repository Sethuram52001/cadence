import json
import os
from unittest.mock import patch

from tests.support import CliTest, sample, reply


class CompatibleTest(CliTest):
    def setUp(self):
        super().setUp()
        self.data = sample()
        self.data["providers"] = [{"kind": "compatible", "authorized": True, "model": "demo"}]
        env = patch.dict(os.environ, CADENCE_CHAT_ENDPOINT="https://example.org/v1/chat/completions",
                         CADENCE_CHAT_MODEL="demo", CADENCE_CHAT_API_KEY="secret")
        env.start()
        self.addCleanup(env.stop)
        transport = patch("http.client.HTTPSConnection")
        self.connection = transport.start().return_value
        self.addCleanup(transport.stop)
        self.response = self.connection.getresponse.return_value
        self.response.status = 200
        self.response.read.side_effect = self.respond

    def respond(self, limit):
        self.payload = json.loads(self.connection.request.call_args.args[2])
        prompt = json.loads(self.payload["messages"][0]["content"])
        answer = {"role": "assistant", "content": json.dumps(reply(prompt))}
        return json.dumps({"model": "demo", "usage": {"prompt_tokens": 30, "completion_tokens": 12},
                           "choices": [{"finish_reason": "stop", "message": answer}]}).encode()

    def test_native_schema_and_brief(self):
        code, out, err = self.run_cli(self.data)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.connection.request.call_args.args[:2], ("POST", "/v1/chat/completions"))
        self.assertTrue(self.payload["response_format"]["json_schema"]["strict"])
        self.assertEqual(out.count("The finding."), 5)
        self.assertIn('"input_tokens": 30', err)

    def test_invalid_secret_stops_before_submission(self):
        os.environ["CADENCE_CHAT_API_KEY"] = "secret\nnext"
        code, _, err = self.run_cli(self.data)
        self.assertEqual(code, 1)
        self.assertNotIn("secret", err)
        self.connection.request.assert_not_called()

    def test_free_limit_never_retries_or_exposes_response(self):
        self.response.status = 429
        code, out, err = self.run_cli(self.data)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("HTTP 429", err)
        self.response.read.assert_not_called()
        self.connection.request.assert_called_once()

    def test_unauthorized_destination_and_model(self):
        for name, value in [("CADENCE_CHAT_ENDPOINT", "http://example.org/chat/completions"),
                            ("CADENCE_CHAT_ENDPOINT", "https://user@example.org/chat/completions"),
                            ("CADENCE_CHAT_MODEL", "other")]:
            with patch.dict(os.environ, {name: value}):
                self.assertEqual(self.run_cli(self.data)[0], 1)
        self.connection.request.assert_not_called()

    def test_invalid_envelopes(self):
        self.response.read.side_effect = None
        for result in [{"model": "other"}, {"model": "demo", "choices": []},
                       {"model": "demo", "choices": [{"finish_reason": "length"}]}]:
            self.response.read.return_value = json.dumps(result).encode()
            self.assertEqual(self.run_cli(self.data)[0], 1)

    def test_prompt_schema_no_api_key(self):
        del os.environ["CADENCE_CHAT_API_KEY"]
        self.data["providers"][0]["structured_output"] = "prompt"
        self.assertEqual(self.run_cli(self.data)[0], 0)
        self.assertNotIn("Authorization", self.connection.request.call_args.args[3])
        self.assertNotIn("response_format", self.payload)
        self.assertIn("output_schema", json.loads(self.payload["messages"][0]["content"]))
