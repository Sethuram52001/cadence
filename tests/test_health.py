from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import plistlib
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cadence.n8n import daemon


class HealthCommandTests(unittest.TestCase):
    def command(self, *, disabled=False, loaded=True, ready=True,
                docker=True, n8n_status=200, database_error=None, keychain_error=None,
                storage_status=200, storage_body=b"# Technology Brief"):
        commands = []
        requests = []

        def run(command, **kwargs):
            commands.append(command[:2])
            response = {
                ("launchctl", "print-disabled"): (
                    0, '"local.cadence.daily-brief" => ' + ("disabled" if disabled else "enabled"),
                ),
                ("launchctl", "print"): (0, "\tpid = 123\n") if loaded else (1, ""),
                ("docker", "inspect"): (0, "true") if docker else (1, ""),
            }
            returncode, stdout = response[tuple(command[:2])]
            return subprocess.CompletedProcess(command, returncode, stdout, "")

        def response(status, content):
            return SimpleNamespace(status=status, read=lambda *_: content)

        class Connection:
            def __init__(self, host, *args, **kwargs):
                self.host = host

            def request(self, method, path, *args, **kwargs):
                requests.append((method, path))
                if self.host == "127.0.0.1" and path == "/healthz/readiness":
                    self.response = response(n8n_status, b"")
                elif path == "/auth/v1/token?grant_type=password":
                    self.response = response(200, b'{"access_token":"test-token"}')
                elif path == "/auth/v1/logout?scope=local":
                    self.response = response(204, b"")
                elif method == "GET" and path.startswith("/storage/v1/object/authenticated/"):
                    self.response = response(storage_status, storage_body)
                else:
                    raise AssertionError((method, path))

            def getresponse(self):
                return self.response

            def close(self):
                pass

        with TemporaryDirectory() as directory, redirect_stdout(io.StringIO()) as output:
            home = Path(directory)
            (home / "connection.json").write_text(json.dumps({
                "project": "testing", "publisher": "example@example.org",
                "host": "database.invalid", "ca": str(home / "ca"),
            }))
            (home / "installed").write_text("testing")
            (home / "deployed").touch()
            if ready:
                (home / "ready-pid").write_text("123")
            codex = home / "codex"
            codex.touch(mode=0o700)
            agents = home / "Library/LaunchAgents"
            agents.mkdir(parents=True)
            with patch("pathlib.Path.home", return_value=home):
                agent_config = daemon.launch_config(home, home, "python", str(home))
            (agents / f"{daemon.LABEL}.plist").write_bytes(plistlib.dumps(agent_config))
            (home / ".codex").mkdir()
            (home / ".codex/auth.json").touch()

            database = Mock()
            database.__enter__ = Mock(return_value=database)
            database.__exit__ = Mock(return_value=False)
            database.execute.return_value.fetchone.return_value = ("cadence_worker",)
            with (patch("cadence.n8n.health.HOME", home),
                  patch("pathlib.Path.home", return_value=home),
                  patch("subprocess.run", side_effect=run),
                  patch("http.client.HTTPConnection", Connection),
                  patch("http.client.HTTPSConnection", Connection),
                  patch("cadence.n8n.health.credentials",
                        return_value=["worker-secret", "sb_publishable_test", "publisher-secret"],
                        side_effect=keychain_error),
                  patch("psycopg.connect", return_value=database, side_effect=database_error),
                  patch("sys.argv", ["daemon", "health"])):
                with self.assertRaises(SystemExit) as result:
                    daemon.cli()
            return result.exception.code, output.getvalue(), commands, requests

    def test_disabled_agent_stays_disabled_and_explains_how_to_start(self):
        code, output, commands, _ = self.command(disabled=True, docker=False)
        self.assertEqual(code, 1)
        self.assertIn("disabled", output)
        self.assertIn("daemon start", output)
        self.assertNotIn(["launchctl", "enable"], commands)
        self.assertNotIn(["launchctl", "bootstrap"], commands)

    def test_ready_setup_uses_readiness_and_storage_read_without_running_workflow(self):
        code, output, _, requests = self.command()
        self.assertEqual(code, 0, output)
        for check in ("Worker", "Docker", "n8n", "Codex", "Supabase database", "Supabase Storage"):
            self.assertIn(f"PASS {check}", output)
        self.assertIn("Live authorization unverified", output)
        self.assertIn(("GET", "/healthz/readiness"), requests)
        self.assertTrue(any(path.startswith("/storage/v1/object/authenticated/")
                            for method, path in requests if method == "GET"))

    def test_loaded_agent_and_unreachable_n8n_explain_which_checks_fail(self):
        code, output, _, _ = self.command(ready=False, n8n_status=503)
        self.assertEqual(code, 1)
        self.assertIn("LaunchAgent loaded but worker readiness is unconfirmed", output)
        self.assertIn("FAIL n8n", output)

    def test_stopped_agent_is_distinct_from_loaded_agent(self):
        code, output, _, _ = self.command(loaded=False)
        self.assertEqual(code, 1)
        self.assertIn("LaunchAgent stopped", output)

    def test_database_failure_omits_secret_and_does_not_block_storage_check(self):
        code, output, _, _ = self.command(database_error=RuntimeError("worker-secret"))
        self.assertEqual(code, 1)
        self.assertIn("FAIL Supabase database", output)
        self.assertIn("PASS Supabase Storage", output)
        self.assertNotIn("worker-secret", output)

    def test_absent_briefs_cannot_verify_storage_read_permissions(self):
        code, output, _, requests = self.command(storage_status=404, storage_body=b'{"code":"NoSuchKey"}')
        self.assertEqual(code, 0, output)
        self.assertIn("UNVERIFIED Supabase Storage", output)
        self.assertEqual(sum(path.startswith("/storage/v1/") for _, path in requests), 3)


    def test_keychain_failure_skips_dependent_checks_without_using_credentials(self):
        code, output, _, requests = self.command(keychain_error=RuntimeError("secret credential"))
        self.assertEqual(code, 1)
        self.assertIn("FAIL Keychain", output)
        self.assertIn("SKIP Supabase database", output)
        self.assertIn("SKIP Supabase Storage", output)
        self.assertNotIn("secret credential", output)
        self.assertEqual(requests, [("GET", "/healthz/readiness")])
