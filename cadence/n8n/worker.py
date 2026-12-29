"""One scheduled or CLI-triggered local n8n brief using Supabase for the queue, history and delivery."""

import fcntl
import http.client
import json
import os
import re
import shutil
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta, time as midnight
from pathlib import Path
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from cadence.execution import ExecutionEngine, Occurrence, Run
from cadence.guardrails import decode_document
from cadence.ingest import collect
from cadence.notes import BriefDestination, SupabaseStorage
from cadence.pool import _article_id, freeze
from cadence.artifacts import BriefArtifacts
from .callbacks import notify
from .drafts import read_draft, save_receipt


ZONE = ZoneInfo("Asia/Kolkata")
PORT = 15680
# Must match the live action wait in n8n/workflows.ts.
WORKFLOW_WAIT = timedelta(seconds=600)


def _trigger(run_id):
    client = http.client.HTTPConnection("127.0.0.1", PORT, timeout=15)
    try:
        client.request("POST", "/webhook/cadence-live", json.dumps({"run_id": run_id}),
                       {"Content-Type": "application/json"})
        response = client.getresponse()
        if not 200 <= response.status < 300:
            raise RuntimeError(f"Local n8n webhook returned HTTP {response.status}")
    finally:
        client.close()


def _claim(queue, run_id):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        row = queue.execute("SELECT * FROM cadence.claim_step(%s)", (run_id,)).fetchone()
        if row is not None:
            return row
        time.sleep(1)
    raise TimeoutError("No matching n8n step arrived within a minute. Check Executions.")


def finish_action(queue, key, callback, status, reference):
    queue.execute("SELECT cadence.finish_step(%s,%s,%s,%s,%s)", (*key, status, reference))
    payload = dict(zip(("run_id", "step", "attempt"), key, strict=True))
    acknowledged = notify(f"http://127.0.0.1:{PORT}", callback, payload)
    queue.execute("SELECT cadence.notify_step(%s,%s,%s,%s)", (*key, acknowledged))
    print(f"{key[1]} {status} | callback acknowledged={acknowledged}", flush=True)
    if acknowledged:
        return

    # The callback may have reached n8n before its HTTP response timed out.
    # Only n8n enqueues the successor, after reading the persisted result.
    successor = {"ingest": "generate", "generate": "publish"}.get(key[1])
    if status == "succeeded" and successor:
        expected = (key[0], successor, 1)
        row = queue.execute(
            "SELECT run_id, step, attempt, scenario, status FROM cadence.steps "
            "WHERE (run_id, step, attempt) = (%s,%s,%s)", expected,
        ).fetchone()
        if row == (*expected, "live", "queued"):
            print(f"n8n already queued {successor} for this run. Continuing.", flush=True)
            return
    raise RuntimeError("Action result saved. Check n8n before resending the notification.")


def previous_stories(storage, day):
    """Read the original links from Cadence's two overlapping daily briefs."""
    seen = set()
    for offset in (1, 2):
        previous = day - timedelta(days=offset)
        status, body = storage.request(
            "GET", f"/storage/v1/object/authenticated/cadence-briefs/daily/{previous}.md")
        if status in (400, 404) and json.loads(body).get("code") == "NoSuchKey":
            continue
        if status != 200:
            raise RuntimeError(f"Previous brief read failed (HTTP {status})")
        links = re.findall(r"^### \[.*\]\(<(https?://[^<>\s]+)>\)$", body.decode(), re.MULTILINE)
        if not links:
            raise ValueError("Previous brief has no recognizable story links")
        seen.update(_article_id(url) for url in links)
    return seen


def _snapshot(config, cutoff, target):
    export = collect(config, cutoff)
    articles, coverage = freeze(export)
    print("48-hour coverage", coverage, flush=True)
    if not articles:
        raise ValueError("No eligible articles")
    requested = export["workflow"].get("count", export.get("shared", {}).get("count", 5))
    if type(requested) is not int or requested < 1:
        raise ValueError("Invalid story count")
    count = min(requested, 5, len(articles))
    print(f"Using {count} eligible stories for this run (requested {requested})", flush=True)
    export["workflow"]["count"] = count
    with target.open("x", encoding="utf-8") as output:
        json.dump(export, output)


def run(config_path: Path, work: Path, dsn: str, storage: SupabaseStorage, *,
        resume_id: str | None = None, scheduled: Occurrence | None = None,
        catch_up=False, child_terminated=None) -> Path:
    """Run a single live daily brief. Return the local draft after verified delivery."""
    work.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (work / ".worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another Cadence worker is active. Wait before retrying.") from None
        return _run(config_path, work, dsn, storage, resume_id=resume_id, scheduled=scheduled,
                    catch_up=catch_up, child_terminated=child_terminated)


def _run(config_path, work, dsn, storage, *, resume_id, scheduled, catch_up, child_terminated):
    os.environ.setdefault("CADENCE_CODEX_HOME", str(Path.home() / ".codex"))
    if not shutil.which("codex") or not (Path(os.environ["CADENCE_CODEX_HOME"]) / "auth.json").is_file():
        raise RuntimeError("Check the local Codex login")
    config = decode_document(config_path.read_text(encoding="utf-8"))
    config["providers"] = [{"kind": "codex", "model": "gpt-6-luna", "authorized": True}]
    config["workflow"]["corrective_retries"] = 0
    workflow = config["workflow"]["id"]
    day = datetime.now(ZONE).date()
    occurrence = scheduled or Occurrence(workflow, datetime.combine(day, midnight.min, ZONE))
    if scheduled and (resume_id or scheduled.workflow != workflow
                      or scheduled.scheduled_at.astimezone(ZONE).date() != day
                      or scheduled.scheduled_at > datetime.now(UTC)):
        raise ValueError("Invalid scheduled occurrence")
    if child_terminated is not None and (not scheduled or catch_up):
        raise ValueError("Recovery requires an explicit scheduled occurrence")
    recovery_request = work / f".retry-{day}"
    if scheduled and child_terminated is None and recovery_request.exists():
        raise RuntimeError("An explicit recovery request exists. Inspect n8n before resuming.")
    import psycopg
    from cadence.postgres_history import PostgresHistory

    history = PostgresHistory(dsn)
    try:
        existing = history.read(occurrence.id)
    except KeyError:
        if resume_id:
            raise RuntimeError("No matching daily history to resume") from None
    else:
        if not resume_id or existing.status != "generating" or existing.artifact:
            raise RuntimeError(f"Existing daily run is {existing.status}. Review its history.")
    status, body = storage.request("GET", f"/storage/v1/object/authenticated/cadence-briefs/daily/{day}.md")
    if status == 200:
        raise RuntimeError(f"Brief already exists for {day}")
    if status not in (400, 404) or json.loads(body).get("code") != "NoSuchKey":
        raise RuntimeError(f"Storage preflight failed (HTTP {status})")

    run_id = f"daily-{day}" if scheduled else resume_id or str(uuid4())
    if child_terminated is not None:
        from .retry_unclaimed import verify_expired_ingest

        if recovery_request.exists():
            previous_id = recovery_request.read_text().strip()
            if not previous_id:
                raise RuntimeError("The last recovery request ID is missing. Review n8n Executions.")
            try:
                prior_uuid = UUID(previous_id)
                if prior_uuid.version != 4 or str(prior_uuid) != previous_id:
                    raise ValueError
            except ValueError:
                raise RuntimeError("The last recovery request ID is invalid. Review n8n Executions.") from None
        else:
            previous_id = run_id
        with psycopg.connect(dsn, autocommit=True, prepare_threshold=None) as queue:
            verify_expired_ingest(queue, previous_id, child_terminated, now=datetime.now(UTC))
        run_id = str(uuid4())
    folder = work.resolve() / run_id
    source = folder / "articles.json"
    files = BriefArtifacts(folder, source, workflow)
    draft = None
    claimed = None
    reference = None

    def record_failure(pending, error):
        history.record_publication_failure(pending.id, pending.delivery_attempts, type(error).__name__)

    with psycopg.connect(dsn, autocommit=True, prepare_threshold=None) as queue:
        print(f"Starting {occurrence.id} | n8n request {run_id} | gpt-6-luna", flush=True)
        actions = ("ingest", "generate", "publish")
        trigger = not scheduled or child_terminated is not None
        if resume_id:
            rows = queue.execute(
                "SELECT step, attempt, status, artifact FROM cadence.steps "
                "WHERE run_id=%s ORDER BY enqueued_at", (run_id,)
            ).fetchall()
            if rows != [("ingest", 1, "succeeded", str(source)), ("generate", 1, "queued", None)]:
                raise SystemExit("Queue changed. Inspect the execution before continuing.")
            saved = decode_document(source.read_text())
            if (saved["providers"] != config["providers"] or saved["workflow"]["id"] != workflow
                    or saved["workflow"].get("corrective_retries") != 0
                    or datetime.fromisoformat(saved["cutoff"]) != existing.started_at):
                raise SystemExit("Saved input does not match the original run.")
            claimed = existing
            reference = str(source)
            actions = actions[1:]
            trigger = False
            print("Resuming queued generation from the saved feed snapshot.", flush=True)
        elif scheduled and child_terminated is None:
            ingest = queue.execute(
                "SELECT status, enqueued_at FROM cadence.steps "
                "WHERE run_id = %s AND step = 'ingest' AND attempt = 1",
                (run_id,),
            ).fetchone()
            if ingest and ingest[0] == "queued" and datetime.now(UTC) - ingest[1] >= WORKFLOW_WAIT:
                raise RuntimeError("The queued ingest is past the n8n wait window. "
                                   "Inspect n8n and use retry_unclaimed if eligible.")
            # Startup/wake can supply a missed trigger only if n8n has not queued ingest.
            trigger = catch_up and not ingest
        if not resume_id:
            folder.mkdir(mode=0o700, parents=True)
        if child_terminated is not None:
            # Persist the request first. A lost webhook acknowledgement may still have enqueued work.
            pending_request = recovery_request.with_suffix(".pending")
            pending_request.write_text(run_id + "\n")
            pending_request.replace(recovery_request)
        if trigger:
            _trigger(run_id)
        for expected in actions:
            request, step, attempt, scenario, callback, prior = _claim(queue, run_id)
            key = request, step, attempt
            try:
                if (request, step, attempt, scenario, prior) != (run_id, expected, 1, "live", reference):
                    raise ValueError("Unexpected action identity or prior artifact")
                if datetime.now(ZONE).date() != day:
                    raise ValueError("Date changed during the run")
                if step == "ingest":
                    started = datetime.now(UTC)
                    candidate = Run(occurrence.id, occurrence.scheduled_at, started)
                    if not history.claim(candidate):
                        raise RuntimeError("Daily run already claimed")
                    claimed = candidate
                    cutoff = occurrence.scheduled_at if scheduled else started
                    if scheduled:
                        seen = previous_stories(storage, day)
                        previous = config.get("previous", {})
                        if previous.get("workflow_id") == workflow:
                            seen.update(previous["ids"])
                        config["previous"] = {"workflow_id": workflow, "ids": sorted(seen)}
                    _snapshot(config, cutoff, source)
                    reference = str(source)
                elif step == "generate":
                    if history.read(occurrence.id) != claimed:
                        raise RuntimeError("History changed before generation")
                    cutoff = occurrence.scheduled_at if scheduled else claimed.started_at
                    reference = files.generate(occurrence.id, cutoff=cutoff)
                    draft = Path(reference)
                    save_receipt(draft)
                    history.update(claimed, replace(claimed, status="ready", artifact=reference))
                else:
                    with history.publication_lock(occurrence.id, wait=True):
                        content, verified = read_draft(draft)
                        if not verified:
                            raise ValueError("Saved brief has no integrity receipt")
                        destination = BriefDestination(storage, day, content, confirmed_absent=False)
                        engine = ExecutionEngine(history, files.generate, clock=lambda: datetime.now(UTC))
                        published = engine.deliver(occurrence.id, destination, on_failure=record_failure)
                        if published.status != "published" or history.read(occurrence.id) != published:
                            raise RuntimeError("Unexpected publication history")
            except Exception as error:
                print(f"Stopped at {step} ({type(error).__name__})", flush=True)
                if claimed and step != "publish" and history.read(occurrence.id) == claimed:
                    history.update(claimed, replace(claimed, status="generation_failed"))
                failure = "contract" if isinstance(error, ValueError) else "failed"
                finish_action(queue, key, callback, failure, None)
                raise RuntimeError(f"Check n8n and history for {occurrence.id}") from None
            finish_action(queue, key, callback, "succeeded", reference)
    print(f"PASS | {occurrence.id} | published once | exact Storage readback", flush=True)
    return draft
