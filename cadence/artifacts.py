"""Generate and publish local brief artifacts for Cadence runners."""

from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import cli
from .execution import UncertainDelivery
from .guardrails import decode_document


def _brief_filename(run_id: str) -> str:
    return sha256(run_id.encode()).hexdigest() + ".md"


def brief_artifact_path(root: Path, run_id: str) -> Path:
    return root / "artifacts" / _brief_filename(run_id)


class BriefArtifacts:
    def __init__(self, root: Path, source: Path, workflow_id: str):
        self.root = root.resolve()
        self.source = source
        self.workflow_id = workflow_id

    def _artifact(self, key: str) -> Path:
        return brief_artifact_path(self.root, key)

    def _publication(self, key: str) -> Path:
        return self.root / "published" / _brief_filename(key)

    def generate(self, run_id: str, *, cutoff: datetime | None = None, time_limit=None,
                 primary_time_limit=None) -> str:
        data = decode_document(self.source.read_text(encoding="utf-8"))
        return self.generate_export(run_id, data, cutoff=cutoff, time_limit=time_limit,
                                    primary_time_limit=primary_time_limit)

    def generate_export(self, run_id: str, data: dict, *, cutoff: datetime | None = None,
                        time_limit=None, primary_time_limit=None) -> str:
        if (not isinstance(data, dict)
                or not isinstance(data.get("workflow"), dict)
                or data["workflow"].get("id") != self.workflow_id):
            raise ValueError("Brief export does not match the worker's workflow")
        if cutoff is not None:
            value = data.get("cutoff")
            if not isinstance(value, str) or datetime.fromisoformat(value) != cutoff:
                raise ValueError("Export cutoff must match the scheduled instant")
        providers = data.get("providers")
        if not isinstance(providers, list) or len(providers) != 1:
            raise ValueError("A scheduled brief requires exactly one provider")

        artifact = self._artifact(run_id)
        artifact.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with TemporaryDirectory(dir=artifact.parent) as output:
            work = Path(output)
            result = cli.run(data, work, cli.PROVIDERS, emit_brief=False, time_limit=time_limit,
                             primary_time_limit=primary_time_limit)
            if data.get("fallback_provider") is not None:
                review = json.loads((work / "review.json").read_text(encoding="utf-8"))
                attempts = []
                for attempt in review["attempts"]:
                    calls = [
                        {key: call[key] for key in ("step", "number", "requested_model", "model")}
                        for call in attempt.get("calls", [])
                    ]
                    attempts.append({"role": attempt["role"], "kind": attempt["kind"],
                                     "model": attempt["requested_model"], "calls": calls,
                                     "succeeded": "file" in attempt})
                artifact.with_suffix(".models.json").write_text(
                    json.dumps(attempts, indent=2) + "\n", encoding="utf-8",
                )
            if result:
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
