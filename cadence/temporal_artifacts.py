"""Local file generation and publication for the Temporal worker."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from . import cli
from .execution import UncertainDelivery
from .guardrails import decode_document


class BriefArtifacts:
    def __init__(self, root: Path, source: Path, workflow_id: str):
        self.root = root.resolve()
        self.source = source
        self.workflow_id = workflow_id

    def _name(self, key: str) -> str:
        return sha256(key.encode()).hexdigest() + ".md"

    def _artifact(self, key: str) -> Path:
        return self.root / "artifacts" / self._name(key)

    def _publication(self, key: str) -> Path:
        return self.root / "published" / self._name(key)

    def generate(self, run_id: str) -> str:
        data = decode_document(self.source.read_text(encoding="utf-8"))
        if (not isinstance(data, dict)
                or not isinstance(data.get("workflow"), dict)
                or data["workflow"].get("id") != self.workflow_id):
            raise ValueError("Brief export does not match the worker's workflow")
        providers = data.get("providers")
        if not isinstance(providers, list) or len(providers) != 1:
            raise ValueError("A scheduled brief requires exactly one provider")

        artifact = self._artifact(run_id)
        artifact.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with TemporaryDirectory(dir=artifact.parent) as output:
            work = Path(output)
            if cli.run(data, work, cli.PROVIDERS, emit_brief=False):
                raise ValueError("Technology Brief generation failed")
            brief, = work.glob("*.md")
            artifact.hardlink_to(brief)
        return str(artifact)

    def lookup(self, key: str):
        try:
            published = self._publication(key).stat()
        except FileNotFoundError:
            return "missing"
        try:
            artifact = self._artifact(key).stat()
        except FileNotFoundError:
            return "unknown"
        if (published.st_dev, published.st_ino) == (artifact.st_dev, artifact.st_ino):
            return "published"
        return "unknown"

    def publish(self, key: str, artifact: str) -> None:
        if Path(artifact) != self._artifact(key):
            raise ValueError("Publication refers to an unexpected artifact")
        published = self._publication(key)
        published.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        try:
            published.hardlink_to(artifact)
        except FileExistsError:
            if self.lookup(key) != "published":
                raise UncertainDelivery("A different file occupies the publication path") from None
