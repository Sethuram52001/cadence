"""Verify Cadence's worker and client against disposable Temporal and PostgreSQL servers."""

import argparse
import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from psycopg.conninfo import make_conninfo
from temporalio.client import WorkflowFailureError
from temporalio.exceptions import ActivityError, ApplicationError
from temporalio.testing import WorkflowEnvironment

from cadence.execution import Occurrence


async def cli(env, *args, expected=0):
    command = [sys.executable, "-m", "cadence.temporal_cli", *args]
    process = await asyncio.create_subprocess_exec(
        *command, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=120)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode != expected:
        raise RuntimeError(f"{args[0]} exited {process.returncode}: {stderr.decode()}")
    return stdout.decode()


async def check(temporal, root, env, source, save_brief):
    workflow_id = json.loads(source.read_text(encoding="utf-8"))["workflow"]["id"]
    output = root / "briefs"
    due = (datetime.now(timezone.utc) - timedelta(hours=4)).isoformat()
    address = ("--address", temporal.client.service_client.config.target_host)
    occurrence = (workflow_id, "--scheduled-at", due)
    command = [sys.executable, "-m", "cadence.temporal_cli", *address,
               "worker", workflow_id, str(source), "--output", str(output)]

    async def serve(worker_env, check_run):
        with (root / "worker.log").open("a", encoding="utf-8") as log:
            worker = await asyncio.create_subprocess_exec(
                *command, env=worker_env, stdout=log, stderr=log,
            )
            try:
                await check_run()
            except Exception:
                print((root / "worker.log").read_text(encoding="utf-8")[-1500:], file=sys.stderr)
                raise
            finally:
                if worker.returncode is None:
                    worker.terminate()
                    await worker.wait()

    async def outage():
        await cli(env, *address, "submit", *occurrence, "--wait", expected=1)
        run_id = Occurrence(workflow_id, datetime.fromisoformat(due)).id
        try:
            await temporal.client.get_workflow_handle(run_id).result()
        except WorkflowFailureError as error:
            assert isinstance(error.cause, ActivityError)
            assert isinstance(error.cause.cause, ApplicationError)
            assert error.cause.cause.type == "ConnectionError"
        else:
            raise AssertionError("Expected the unavailable history database to fail admission")
        assert not output.exists()
        await cli(env, "status", *occurrence, expected=1)

    failing_env = dict(env, CADENCE_DATABASE_URL=make_conninfo(host=str(root / "missing")))
    await serve(failing_env, outage)

    async def success():
        run_id = await cli(env, *address, "submit", *occurrence)
        assert run_id.strip()
        await cli(env, *address, "submit", *occurrence, "--wait")
        record = json.loads(await cli(env, "status", *occurrence))
        assert record["status"] == "published" and record["delivery_attempts"] == 1
        assert datetime.fromisoformat(record["scheduled_at"]) == datetime.fromisoformat(due)
        assert datetime.fromisoformat(record["started_at"]) > datetime.fromisoformat(due)
        brief, = (output / "published").glob("*.md")
        assert brief.read_bytes() == Path(record["artifact"]).read_bytes()
        assert brief.read_text(encoding="utf-8").count("### [") == 5
        assert len(list((output / "artifacts").glob("*.md"))) == 1

    await serve(env, success)
    record = json.loads(await cli(env, "status", *occurrence))
    assert record["status"] == "published"
    assert "# Technology Brief" not in (root / "worker.log").read_text(encoding="utf-8")
    if save_brief is not None:
        with save_brief.open("xb") as destination:
            destination.write(Path(record["artifact"]).read_bytes())
    print("Passed real Temporal and PostgreSQL integration, outage, duplicate submission and publication")


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--save-brief", type=Path)
    args = parser.parse_args()
    source = args.input.resolve()
    with TemporaryDirectory(prefix="cadence-integration-") as directory:
        root = Path(directory)
        socket_dir = root / "pg"
        socket_dir.mkdir()
        subprocess.run(["initdb", "-D", str(root / "data"), "-A", "trust",
                        "--no-locale", "--encoding=UTF8"],
                       check=True, stdout=subprocess.DEVNULL)
        with (root / "postgres.log").open("w") as log:
            postgres = subprocess.Popen(
                ["postgres", "-D", str(root / "data"), "-k", str(socket_dir),
                 "-c", "listen_addresses="], stdout=log, stderr=log,
            )
            try:
                for _ in range(50):
                    ready = subprocess.run(["pg_isready", "-h", str(socket_dir)],
                                           stdout=subprocess.DEVNULL).returncode == 0
                    if ready:
                        break
                    if postgres.poll() is not None:
                        raise RuntimeError("Temporary PostgreSQL failed to start")
                    await asyncio.sleep(0.2)
                else:
                    raise RuntimeError("Temporary PostgreSQL was not ready")
                dsn = make_conninfo(host=str(socket_dir), dbname="postgres")
                subprocess.run(["psql", dsn, "-v", "ON_ERROR_STOP=1",
                                "-f", "migrations/001_execution_history.sql"],
                               check=True, stdout=subprocess.DEVNULL)
                env = dict(os.environ, CADENCE_DATABASE_URL=dsn)
                async with await WorkflowEnvironment.start_local(download_dest_dir=str(root)) as temporal:
                    await check(temporal, root, env, source, args.save_brief)
            finally:
                if postgres.poll() is None:
                    postgres.terminate()
                    postgres.wait(timeout=15)


if __name__ == "__main__":
    asyncio.run(main())
