"""Read-only checks for the local daily brief."""
from datetime import datetime, timedelta
import http.client
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess

import psycopg

from .daemon import LABEL, ZONE
from .keychain import credentials
from .supabase import HOME, open_worker_db, publisher_storage
from .worker import PORT


def _command(*arguments):
    try:
        result = subprocess.run(arguments, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def _worker_ready():
    domain = f"gui/{os.getuid()}"
    disabled = _command("launchctl", "print-disabled", domain)
    if re.search(rf'"{re.escape(LABEL)}"\s*=>\s*(disabled|true)\b', disabled or ""):
        return "FAIL", "LaunchAgent disabled. Use daemon start to enable it."
    job = _command("launchctl", "print", f"{domain}/{LABEL}")
    if job is None:
        if disabled is None:
            return "FAIL", "Cannot inspect launchd. Run the check in the logged-in Mac session."
        return "FAIL", "LaunchAgent stopped. Check installation or use daemon start."
    pid = re.search(r"^\s*pid\s*=\s*(\d+)\s*$", job, re.MULTILINE)
    try:
        ready_pid = (HOME / "ready-pid").read_text().strip()
    except OSError:
        ready_pid = None
    if not pid or ready_pid != pid.group(1):
        return "FAIL", "LaunchAgent loaded but worker readiness is unconfirmed. Check daily.log."
    return "PASS", "LaunchAgent worker reported ready."


def _n8n_ready():
    connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=5)
    try:
        connection.request("GET", "/healthz/readiness")
        return connection.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def _check_codex():
    plist = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
    try:
        with plist.open("rb") as source:
            env = plistlib.load(source)["EnvironmentVariables"]
        binary = shutil.which("codex", path=env["PATH"])
        login = Path(env["CADENCE_CODEX_HOME"]) / "auth.json"
        if binary and login.is_file() and os.access(login, os.R_OK):
            return "PASS", "Codex CLI and login file present. Live authorization unverified."
    except (OSError, KeyError, ValueError, TypeError, plistlib.InvalidFileException):
        pass
    return "FAIL", "Check Codex CLI and the login file in the LaunchAgent environment."


def _supabase_checks():
    try:
        params = json.loads((HOME / "connection.json").read_text())
        if ((HOME / "installed").read_text() != params["project"]
                or not (HOME / "deployed").is_file()):
            raise ValueError("Incomplete setup")
    except (OSError, ValueError, TypeError, KeyError):
        yield "Supabase setup", "FAIL", "Complete or repair the local Supabase deployment."
        yield "Supabase database", "SKIP", "Check Supabase setup first."
        yield "Supabase Storage", "SKIP", "Check Supabase setup first."
        return
    try:
        worker, key, publisher = credentials(params["project"])
    except (OSError, ValueError, RuntimeError, TypeError):
        yield "Keychain", "FAIL", "Unlock the login Keychain or use daemon credentials."
        yield "Supabase database", "SKIP", "Check the Keychain credentials first."
        yield "Supabase Storage", "SKIP", "Check the Keychain credentials first."
        return

    try:
        with open_worker_db(params, worker) as db:
            db.execute("SELECT run_id FROM cadence.steps LIMIT 0")
    except (OSError, psycopg.Error, RuntimeError, ValueError, KeyError):
        yield "Supabase database", "FAIL", "Check network access, the Supabase CA and worker credentials."
    else:
        yield "Supabase database", "PASS", "Worker can read run and step records."

    try:
        with publisher_storage(params, key, publisher) as storage:
            today = datetime.now(ZONE).date()
            for days_ago in range(3):
                day = today - timedelta(days=days_ago)
                status, body = storage.request(
                    "GET", f"/storage/v1/object/authenticated/cadence-briefs/daily/{day}.md",
                )
                if status == 200:
                    yield "Supabase Storage", "PASS", "Publisher can read a recent brief."
                    return
                if status not in (400, 404):
                    raise RuntimeError("Read denied")
                error = json.loads(body)
                if not isinstance(error, dict) or error.get("code") != "NoSuchKey":
                    raise RuntimeError("Read denied")
    except (OSError, http.client.HTTPException, RuntimeError, ValueError, TypeError, KeyError):
        yield "Supabase Storage", "FAIL", "Check publisher sign-in and Storage read permissions."
    else:
        yield "Supabase Storage", "UNVERIFIED", "No recent brief found. Verify readback after publication."


def report_health():
    state, advice = _worker_ready()
    checks = [("Worker", state, advice)]
    running = _command("docker", "inspect", "--format", "{{.State.Running}}", "cadence-supabase-n8n-1")
    if running is None or running.strip() != "true":
        checks.append(("Docker", "FAIL", "Check Docker Desktop and the dedicated n8n container."))
        checks.append(("n8n", "SKIP", "Check the dedicated Docker container first."))
    else:
        checks.append(("Docker", "PASS", "Dedicated n8n container is running."))
        if _n8n_ready():
            checks.append(("n8n", "PASS", "Local readiness endpoint responded."))
        else:
            checks.append(("n8n", "FAIL", "Check the n8n container log and local readiness endpoint."))
    checks.append(("Codex", *_check_codex()))
    checks.extend(_supabase_checks())
    for name, state, advice in checks:
        print(f"{state} {name} | {advice}")
    return int(any(state == "FAIL" for _, state, _ in checks))
