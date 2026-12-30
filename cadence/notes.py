"""Publish a saved daily Technology Brief for pickup by iPhone Shortcuts."""

import argparse
from datetime import date, datetime, timezone
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
import re
import sys
from typing import Protocol

from .editions import DAILY
from .execution import ExecutionEngine, History, Occurrence, RetryablePublication, Run, UncertainDelivery


MAX_BRIEF_BYTES = 1_048_576


class PublicationHistory(History, Protocol):
    def record_publication_failure(self, run_id: str, attempt: int, reason: str) -> None: ...


class BriefDestination:
    def __init__(self, storage, day: date, content: bytes, confirmed_absent: bool, *,
                 allow_retry: bool = False, edition=DAILY):
        self.confirmed_absent = confirmed_absent
        self.allow_retry = allow_retry
        self.storage = storage
        self.path = edition.storage_path(day)
        self.content = content

    def readback(self):
        status, data = self.storage.request("GET", "/storage/v1/object/authenticated/" + self.path)
        if status == 200:
            return "published" if data == self.content else "conflicting"
        if status in (400, 404):
            try:
                error = json.loads(data)
            except ValueError:
                return "unknown"
            if isinstance(error, dict) and error.get("code") == "NoSuchKey":
                return "absent_or_denied"
        return "unknown"

    def lookup(self, key: str):
        outcome = self.readback()
        if outcome == "published":
            return outcome
        # Storage can mask a denied read as NoSuchKey.
        if outcome == "absent_or_denied" and self.confirmed_absent:
            return "missing"
        return "unknown"

    def lookup_after_rejection(self, key: str):
        """Recheck the target before another create-only request."""
        outcome = self.readback()
        if outcome == "published":
            return outcome
        if self.allow_retry and outcome == "absent_or_denied":
            return "missing"
        return "unknown"

    def publish(self, key: str, artifact: str) -> None:
        status, _ = self.storage.request("POST", "/storage/v1/object/" + self.path, self.content)
        outcome = self.readback()
        if outcome == "published":
            return
        # A rate-limit rejection with no visible object permits one more
        # create-only request. NoSuchKey alone can hide a denied read.
        if self.allow_retry and status == 429 and outcome == "absent_or_denied":
            raise RetryablePublication("Storage rejected the create with HTTP 429")
        raise UncertainDelivery(f"Upload returned HTTP {status} without matching readback")


def publish_brief(history: PublicationHistory, storage, day: date,
                  content: bytes, now: datetime, *, confirmed_absent: bool = False) -> Run:
    if len(content) > MAX_BRIEF_BYTES or not content.decode("utf-8").startswith("# Technology Brief\n"):
        raise ValueError("Expected a UTF-8 Technology Brief up to 1 MiB")
    scheduled = datetime.combine(day, datetime.min.time(), timezone.utc)
    if scheduled > now:
        raise ValueError("Choose a due UTC date")
    occurrence = Occurrence(f"notes-daily:{storage.project}", scheduled)
    destination = BriefDestination(storage, day, content, confirmed_absent)
    reference = f"{destination.path}#sha256={sha256(content).hexdigest()}"
    engine = ExecutionEngine(history, lambda _: reference, clock=lambda: now)
    run = engine.accept_local(occurrence) or history.read(occurrence.id)
    if run.artifact != reference:
        raise ValueError("This date already has a different or incomplete artifact")

    def record_failure(pending: Run, error: Exception) -> None:
        # Never store response bodies, connection strings or error messages.
        history.record_publication_failure(pending.id, pending.delivery_attempts,
                                           type(error).__name__)

    return engine.deliver(occurrence.id, destination, on_failure=record_failure)


class SupabaseStorage:
    def __init__(self, project: str, api_key: str, token: str):
        if not re.fullmatch("[a-z0-9]{1,63}", project):
            raise ValueError("Expected a Supabase project reference")
        if not api_key.startswith("sb_publishable_") or not token or token.startswith("sb_"):
            raise ValueError("Expected publishable key and publisher access token")
        self.project = project
        self.headers = {"apikey": api_key, "Authorization": f"Bearer {token}"}

    def request(self, method: str, path: str, body: bytes | None = None) -> tuple[int, bytes]:
        headers = self.headers.copy()
        if body is not None:
            headers.update({"Content-Type": "text/markdown", "x-upsert": "false"})
        connection = http.client.HTTPSConnection(f"{self.project}.supabase.co", timeout=20)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, response.read(MAX_BRIEF_BYTES + 1)
        finally:
            connection.close()


def required(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise ValueError(f"Set {name}")
    return value


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("brief", type=Path)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--confirmed-absent", action="store_true",
                        help="Retry creation only after independently verifying the object is absent")
    args = parser.parse_args(argv)
    try:
        storage = SupabaseStorage(required("CADENCE_SUPABASE_PROJECT"),
                                  required("CADENCE_SUPABASE_PUBLISHABLE_KEY"),
                                  required("CADENCE_PUBLISHER_ACCESS_TOKEN"))
        dsn = required("CADENCE_DATABASE_URL")
        from .postgres_history import PostgresHistory
        with args.brief.open("rb") as source:
            content = source.read(MAX_BRIEF_BYTES + 1)
        run = publish_brief(PostgresHistory(dsn), storage, args.date,
                            content, datetime.now(timezone.utc), confirmed_absent=args.confirmed_absent)
    except ImportError:
        print("Install the temporal-prototype extra for PostgreSQL", file=sys.stderr)
        return 1
    except (ValueError, RuntimeError, KeyError, OSError, http.client.HTTPException) as error:
        print(f"Publication unconfirmed ({type(error).__name__}). Check history and storage.",
              file=sys.stderr)
        if isinstance(error, UncertainDelivery) or (
            isinstance(error, ValueError) and str(error).startswith(
                ("Set CADENCE_", "Expected ", "Choose a due", "This date")
            )
        ):
            print(error, file=sys.stderr)
        return 1
    print(json.dumps({"id": run.id, "status": run.status, "artifact": run.artifact,
                      "attempts": run.delivery_attempts}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
