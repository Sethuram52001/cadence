import json
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cadence.temporal_artifacts import BriefArtifacts


class BriefArtifactsTest(unittest.TestCase):
    def test_generates_and_reuses_a_real_brief_without_overwriting_publication(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.json"
            data = json.loads(Path("examples/brief.json").read_text())
            data["providers"] = data["providers"][:1]
            source.write_text(json.dumps(data))
            output = BriefArtifacts(root / "output", source, data["workflow"]["id"])
            key = "run:/does-not-become-a-path"
            stdout = StringIO()
            with redirect_stdout(stdout):
                artifact = output.generate(key)
            self.assertEqual(stdout.getvalue(), "")
            self.assertEqual(output.lookup(key), "missing")
            output.publish(key, artifact)
            output.publish(key, artifact)
            self.assertEqual(output.lookup(key), "published")
            published, = (root / "output" / "published").glob("*.md")
            self.assertEqual(Path(artifact).read_bytes(), published.read_bytes())
            self.assertEqual(published.read_text().count("### ["), 5)
