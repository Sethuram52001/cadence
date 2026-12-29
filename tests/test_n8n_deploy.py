from pathlib import Path
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cadence.n8n import supabase


class RefreshWorkflowTests(unittest.TestCase):
    def test_refresh_publishes_child_and_parent_before_enabling_extended_budget(self):
        for fail_child in (False, True):
            with self.subTest(fail_child=fail_child), TemporaryDirectory() as directory:
                home = Path(directory)
                events = []

                def command(args, **kwargs):
                    if "publish:workflow" in args:
                        workflow = args[-1]
                        events.append(workflow)
                        self.assertFalse(marker.exists())
                        if fail_child:
                            raise CalledProcessError(1, args)
                    elif "up" in args:
                        events.append("restart")
                        self.assertFalse(marker.exists())

                marker = home / supabase.EXTENDED_GENERATION_MARKER
                with patch.object(supabase, "HOME", home), patch("subprocess.run", side_effect=command):
                    settings = {"host": "database.invalid", "sslrootcert": "example-ca"}
                    if fail_child:
                        with self.assertRaises(CalledProcessError):
                            supabase.deploy("example", settings, update_schedule=True)
                    else:
                        supabase.deploy("example", settings, update_schedule=True)
                self.assertEqual(marker.exists(), not fail_child)
                if fail_child:
                    self.assertEqual(events, ["--id=cadenceLiveStep", "restart"])
                else:
                    self.assertEqual(events, ["--id=cadenceLiveStep", "--id=cadenceLiveMain", "restart"])
