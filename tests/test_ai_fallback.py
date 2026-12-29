import json

from tests.support import CliTest, reply, sample


class AIFallbackTests(CliTest):
    def test_unavailable_primary_uses_explicit_authorized_model(self):
        data = sample()
        data["fallback_provider"] = {"kind": "fake", "model": "last", "authorized": True}
        submitted = []

        def send(provider, request, audit):
            submitted.append(provider["model"])
            if provider["model"] == "first":
                raise TimeoutError("provider unavailable")
            audit.check(json.dumps(request))
            audit.confirm_model("last")
            return reply(request)

        code, output, error = self.run_cli(data, {"fake": send})
        self.assertEqual(code, 0, error)
        self.assertEqual(submitted, ["first", "last"])
        self.assertIn("The finding.", output)
        review = json.loads((self.output / "review.json").read_text())
        self.assertEqual([attempt["requested_model"] for attempt in review["attempts"]],
                         ["first", "last"])

    def test_fallback_permission_and_budget_are_checked_before_submission(self):
        for authorized, budget, message in ((False, 2, "permission"), (True, 1, "budget")):
            with self.subTest(authorized=authorized, budget=budget):
                data = sample()
                data["fallback_provider"] = {
                    "kind": "fake", "model": "last", "authorized": authorized}
                data["workflow"]["max_model_calls"] = budget
                submitted = []

                def send(provider, request, audit):
                    submitted.append(provider["model"])
                    raise TimeoutError

                code, output, error = self.run_cli(data, {"fake": send})
                self.assertEqual(code, 1)
                self.assertEqual(submitted, ["first"])
                self.assertFalse(output)
                self.assertIn(message, error)

    def test_invalid_model_output_never_switches_provider(self):
        data = sample()
        data["workflow"]["corrective_retries"] = 1
        data["fallback_provider"] = {"kind": "fake", "model": "last", "authorized": True}
        submitted = []

        def send(provider, request, audit):
            submitted.append(provider["model"])
            audit.check(json.dumps(request))
            return "invalid response"

        code, output, _ = self.run_cli(data, {"fake": send})
        self.assertEqual(code, 1)
        self.assertEqual(submitted, ["first", "first"])
        self.assertFalse(output)
