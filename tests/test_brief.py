import json
from unittest.mock import patch

from tests.support import CliTest, reply, sample


class BriefTest(CliTest):
    def test_overview_precedes_depth_and_matches_saved_brief(self):
        code, out, err = self.run_cli(sample())
        self.assertEqual(code, 0, err)
        self.assertEqual(out.encode(), (self.output / "fake.md").read_bytes())
        overview, details = out.split("## Details")
        for i in range(5):
            self.assertIn(f"Story {i}", overview)
            self.assertIn(f"https://example.org/story/{i}", details)
        self.assertNotIn("Story 5", out)

    def test_override_and_restore_shared_count(self):
        data = sample()
        data["workflow"]["count"] = 3
        self.assertEqual(self.run_cli(data)[1].count("### ["), 3)
        del data["workflow"]["count"]
        self.assertEqual(self.run_cli(data)[1].count("### ["), 5)

    def test_bad_count_never_generates(self):
        data = sample()
        for count in (0, -1, True, "five", 7):
            data["workflow"]["count"] = count
            code, out, err = self.run_cli(data, {"fake": lambda *_: self.fail("generated")})
            self.assertNotEqual(code, 0)
            self.assertIn("count", err)
            self.assertFalse(out)

    def test_save_failure(self):
        self.output.mkdir()
        (self.output / "fake.md").mkdir()
        code, out, err = self.run_cli(sample())
        self.assertNotEqual(code, 0)
        self.assertIn("fake.md", err)
        self.assertFalse(out)

    def test_full_pool_and_editorial_settings_reach_provider(self):
        data = sample(31)
        items = data["listings"][0]["pages"][0]["articles"]
        items[-1]["body"] = "Details. " * 5000 + "Decisive result"
        data["workflow"]["private"] = "excluded"
        submitted = []

        def record(provider, request, audit):
            audit.check(json.dumps(request))
            submitted.append(request)
            result = reply(request)
            result["stories"][0] = {"id": request["articles"][-1]["id"],
                                    "overview": request["articles"][-1]["body"][-15:],
                                    "depth": "Explanation"}
            return result

        code, out, err = self.run_cli(data, {"fake": record})
        self.assertEqual(code, 0, err)
        self.assertIn("Decisive result", out)
        request, = submitted
        self.assertEqual([a["body"] for a in request["articles"]], [a["body"] for a in items])
        self.assertNotIn("excluded", str(request))
        self.assertEqual(request["primary"], ["Engineering"])
        self.assertEqual(request["secondary"], ["Storage"])
        for term in ("impact", "technical depth", "variety", "quotas", "five minutes", "supported"):
            self.assertIn(term, request["instructions"])
        self.assertNotIn("Decisive result", err)

    def test_unauthorized_or_incomplete_permission_never_submits(self):
        for permission in (False, "true", {"articles": True, "interests": False}, None):
            data = sample()
            data["providers"][0]["authorized"] = permission
            code, out, err = self.run_cli(data, {"fake": lambda *_: self.fail("submitted")})
            self.assertNotEqual(code, 0)
            self.assertIn("permission", err)
            self.assertFalse(out)

    def test_invalid_provider_output_is_not_saved(self):
        corruptions = {
            "empty": lambda stories: None,
            "invalid type": lambda stories: {"stories": "bad"},
            "truncated": lambda stories: {"stories": stories, "truncated": True},
            "wrong count": lambda stories: {"stories": stories[:-1]},
            "unknown ID": lambda stories: {"id": "invented"},
            "duplicate": lambda stories: {"id": stories[1]["id"]},
            "extra link": lambda stories: {"url": "https://example.com"},
            "no depth": lambda stories: {"depth": " "},
            "substituted URL": lambda stories: {"overview": "[story](https://example.com)"},
            "non-string ID": lambda stories: {"id": []},
        }

        for example, change in corruptions.items():
            with self.subTest(example=example):
                def invalid(provider, request, audit):
                    audit.check(json.dumps(request))
                    result = reply(request)
                    modified = change(result["stories"])
                    if modified is None or "stories" in modified:
                        return modified
                    result["stories"][0].update(modified)
                    return result

                code, out, err = self.run_cli(sample(), {"fake": invalid})
                self.assertNotEqual(code, 0)
                self.assertFalse(out)
                self.assertFalse((self.output / "fake.md").exists())

    def test_metrics_are_separate_and_unavailable_usage_is_unknown(self):
        for usage in (None, {"input_tokens": 150, "output_tokens": 42}):
            def generate(provider, request, audit):
                audit.check(json.dumps(request))
                audit.confirm_model(provider["model"])
                audit.usage(**(usage or {}))
                return reply(request)

            with patch("time.monotonic", side_effect=[12.5, 14.0]):
                code, out, err = self.run_cli(sample(), {"fake": generate})
            self.assertEqual(code, 0, err)
            metrics = json.loads(err.splitlines()[-1])
            self.assertEqual(metrics["model"], "first")
            self.assertEqual(metrics["elapsed_seconds"], 1.5)
            self.assertEqual(metrics["usage"], usage or "unknown")
            self.assertNotIn("elapsed_seconds", out)

    def test_timeout_is_reported_without_fallback(self):
        def unavailable(provider, request, audit):
            audit.check(json.dumps(request))
            raise TimeoutError("private content")

        data = sample()
        data["providers"][0]["fallback"] = "codex"
        code, out, err = self.run_cli(data, {"fake": unavailable,
                                              "codex": lambda *_: self.fail("fallback")})
        self.assertNotEqual(code, 0)
        self.assertIn("timed out", err)
        self.assertNotIn("private content", err)
        self.assertFalse(out)

    def test_malformed_input_fails_before_any_attempt(self):
        for config in ({"providers": []}, {"providers": [None]},
                       {"providers": sample()["providers"] * 3},
                       {"providers": sample()["providers"] + [{"authorized": True}]},
                       {"workflow": {}}, {"listings": None}, {"shared": None}):
            with self.subTest(keys=list(config)):
                code, out, err = self.run_cli({**sample(), **config}, {
                    "fake": lambda *_: self.fail("invalid configuration submitted")
                })
                self.assertNotEqual(code, 0)
                self.assertFalse(out)
                self.assertTrue(err)

    def test_article_markup_and_control_characters_cannot_change_the_rendered_links(self):
        data = sample()
        first = data["listings"][0]["pages"][0]["articles"][0]
        first["title"] = "Update](https://wrong.example)\n\x1b[2J"
        first["body"] = "The update. <img src=//wrong.example>"
        code, out, err = self.run_cli(data)
        self.assertEqual(code, 0, err)
        self.assertNotIn("](https://wrong.example)", out)
        self.assertNotIn("<img", out)
        self.assertNotIn("\x1b", out)
        self.assertIn("](<https://example.org/story/0>)", out)

    def test_rejects_invisible_text_and_autolinks(self):
        for value in ("\0", "\u200b", "Visit www.invented.example", "mailto:user@example.org"):
            def invalid(provider, request, audit):
                audit.check(json.dumps(request))
                result = reply(request)
                result["stories"][0]["depth"] = value
                return result

            code, out, err = self.run_cli(sample(), {"fake": invalid})
            self.assertNotEqual(code, 0)
            self.assertFalse(out)

    def test_unknown_fake_model_is_rejected(self):
        data = sample()
        data["providers"][0]["model"] = "lats"
        code, out, err = self.run_cli(data)
        self.assertNotEqual(code, 0)
        self.assertIn("model", err)
        self.assertFalse(out)

    @patch("sys.version_info", (3, 14, 11, "final", 0))
    def test_unsupported_python_stops_before_generation(self):
        code, out, err = self.run_cli(sample(), {"fake": lambda *_: self.fail("generated")})
        self.assertNotEqual(code, 0)
        self.assertIn("Python 3.15", err)
        self.assertFalse(out)
        self.assertFalse(self.output.exists())
