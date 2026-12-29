"""Report daily brief failures through a configured notification sender."""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from typing import Protocol


class Outcome(StrEnum):
    RETRY_PENDING = "retry_pending"
    RECOVERED = "recovered"
    RETRIES_EXHAUSTED = "retries_exhausted"
    PARTIAL_SUCCESS = "partial_success"
    DELIVERY_UNCERTAIN = "delivery_uncertain"
    INTERVENTION_REQUIRED = "intervention_required"


class Receipt(StrEnum):
    SENT = "sent"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True)
class FailureEvent:
    workflow: str
    run_id: str
    step: str
    outcome: Outcome


class AlertReceipts(Protocol):
    def claim(self, incident: tuple[str, str, str]) -> Receipt | None:
        """Atomically persist an uncertain receipt or return an existing receipt."""
        ...

    def mark_sent(self, incident: tuple[str, str, str]) -> None:
        """Persist acknowledgement after the sender confirms delivery."""
        ...


_ALERT_DETAILS = {
    Outcome.RETRIES_EXHAUSTED: (
        "Retries are exhausted. Inspect the execution in n8n and check the Cadence worker log."
    ),
    Outcome.PARTIAL_SUCCESS: (
        "The local brief was saved and publication failed. Recover publication using the saved brief."
    ),
    Outcome.DELIVERY_UNCERTAIN: (
        "Delivery is uncertain. Check the persisted run and Storage before attempting recovery."
    ),
    Outcome.INTERVENTION_REQUIRED: (
        "Inspect the execution in n8n and check the Cadence worker log before retrying."
    ),
}


def report_failure(
    event: FailureEvent, receipts: AlertReceipts, send: Callable[[str], None],
) -> Receipt | None:
    """Return the alert receipt, or None while a run can still recover automatically.

    The sender returns only after acknowledgement. If it raises, preserve the
    uncertain receipt and keep the incident from being sent again automatically.
    """
    detail = _ALERT_DETAILS.get(event.outcome)
    if detail is None:
        return None

    incident = event.workflow, event.run_id, event.step
    existing = receipts.claim(incident)
    if existing is not None:
        return existing

    message = f"{event.workflow} run {event.run_id} stopped at {event.step}. {detail}"
    try:
        send(message)
    except Exception:
        return Receipt.UNCERTAIN
    receipts.mark_sent(incident)
    return Receipt.SENT


class LocalReceipts:
    def __init__(self, root: Path):
        self.root = root

    def _path(self, incident):
        return self.root / sha256(json.dumps(incident).encode()).hexdigest()

    def claim(self, incident):
        path = self._path(incident)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            return Receipt.SENT if (path / "sent").is_file() else Receipt.UNCERTAIN
        return None

    def mark_sent(self, incident):
        (self._path(incident) / "sent").touch(mode=0o600)


def _notify_mac(message):
    script = ('on run argv\n'
              'display notification (item 1 of argv) with title "Cadence"\n'
              'end run')
    subprocess.run(["/usr/bin/osascript", "-e", script, message], check=True,
                   capture_output=True, timeout=10)


def local_reporter(home: Path, *, send=None):
    if not (home / "notifications.enabled").is_file():
        return None
    if send is None:
        if sys.platform != "darwin":
            return None
        send = _notify_mac
    receipts = LocalReceipts(home / "alert-receipts")
    return lambda event: report_failure(event, receipts, send)
