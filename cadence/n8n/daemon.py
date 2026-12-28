"""Local Cadence worker for the scheduled n8n Technology Brief."""
import argparse
from datetime import date, datetime, time, timedelta
from getpass import getpass
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import sleep
from zoneinfo import ZoneInfo

from cadence.schedule import DailySchedule

ZONE = ZoneInfo("Asia/Kolkata")
AT = time(8)
LABEL = "local.cadence.daily-brief"


def due_slot(now, at, first_day):
    schedule = DailySchedule("daily-tech-brief", at, ZONE.key, "local")
    slot = schedule.due(now, "local")
    if slot and slot.scheduled_at.astimezone(ZONE).date() >= first_day:
        return slot
    return None


def dispatch(home, now, first_day, catch_up, execute):
    """Consume a local wake signal once, even when Supabase is unreachable."""
    slot = due_slot(now, AT, first_day)
    if slot is None:
        return
    marker = home / f"{now.astimezone(ZONE).date()}.started"
    try:
        with marker.open("x") as stream:
            stream.write(slot.id)
    except FileExistsError:
        return
    execute(slot, catch_up)


def launch_config(root, home, python, paths):
    return {
        "Label": LABEL,
        "ProgramArguments": [str(python), "-u", "-m", "cadence.n8n.daemon", "serve"],
        "WorkingDirectory": str(root),
        "EnvironmentVariables": {"PATH": paths, "CADENCE_CODEX_HOME": str(Path.home() / ".codex")},
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 60,
        "StandardOutPath": str(home / "daily.log"),
        "StandardErrorPath": str(home / "daily.log"),
    }


def ensure_editor(params):
    from .supabase import deploy
    if subprocess.run(["docker", "info"], stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL, timeout=20).returncode:
        subprocess.run(["open", "-g", "-a", "Docker"], check=True)
        for _ in range(60):
            sleep(2)
            if subprocess.run(["docker", "info"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=20).returncode == 0:
                break
        else:
            raise RuntimeError("Docker Desktop did not start")
    deploy(params["project"], {"host": params["host"], "sslrootcert": params["ca"]})


def serve(home, params):
    from .keychain import credentials
    from .supabase import main
    first = date.fromisoformat((home / "first-day").read_text())
    ensure_editor(params)

    def execute(slot, catch_up):
        print(datetime.now(ZONE).isoformat(), "Scheduled", slot.id, "catch-up", catch_up)
        if catch_up:
            if previous is not None:
                ensure_editor(params)
            # Allow an on-time native trigger to finish enqueuing after wake.
            delay = (slot.scheduled_at - datetime.now(ZONE)).total_seconds() + 25
            if delay > 0:
                sleep(delay)
        worker, key, publisher = credentials(params["project"])
        main(None, worker, key, publisher, scheduled=slot, catch_up=catch_up)

    previous = None
    last_day = None
    print("Cadence ready | 08:00 Asia/Kolkata | first eligible date", first)
    while True:
        now = datetime.now(ZONE)
        # Wall time includes Mac sleep. No database polling between runs.
        waking = previous is None or (now - previous).total_seconds() > 35
        if now.time() >= AT and last_day != now.date():
            last_day = now.date()
            try:
                dispatch(home, now, first, waking, execute)
            except (Exception, SystemExit) as error:
                print(now.isoformat(), "Daily run stopped", type(error).__name__, "Review n8n history.")
        previous = now
        sleep(10)


def configure(project, values, verify, credentials):
    verify(None, *values, check_only=True)
    credentials(project, values)
    if credentials(project) != values:
        raise SystemExit("Keychain verification failed.")
    print("Keychain readback PASS")


def control(action):
    import plistlib
    from .supabase import ROOT, HOME, STACK, deploy, main
    from .keychain import credentials
    os.umask(0o077)
    params = json.loads((HOME / "connection.json").read_text())
    if (HOME / "installed").read_text() != params["project"] or not (HOME / "deployed").exists():
        raise SystemExit("Complete the Supabase deployment first.")
    domain = f"gui/{os.getuid()}"
    target = f"{domain}/{LABEL}"
    plist = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
    if action == "serve":
        return serve(HOME, params)
    running = subprocess.run(["launchctl", "print", target], capture_output=True).returncode == 0
    if action == "status":
        print("Agent loaded" if running else "Agent stopped", "| 08:00 IST |", HOME / "daily.log")
        return
    if action in ("stop", "disable"):
        if running:
            subprocess.run(["launchctl", "bootout", target], check=True)
        if action == "disable":
            subprocess.run(["launchctl", "disable", target], check=True)
        subprocess.run(["docker", "stop", "cadence-supabase-n8n-1"], check=True)
        return
    if action == "install":
        if running or plist.exists():
            raise SystemExit("Agent already installed. Use status, start or credentials.")
        bins = [shutil.which(tool) for tool in ("node", "codex", "docker")]
        if not all(bins):
            raise SystemExit("Install Node, Codex CLI and Docker Desktop first.")
        paths = os.pathsep.join(dict.fromkeys([str(Path(binary).parent) for binary in bins]
                                              + ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]))
        subprocess.run(["npm", "--prefix", str(STACK), "run", "build", "--",
                        str(HOME / "scheduled"), "--scheduled"], check=True)
    if action in ("install", "credentials"):
        if not sys.stdin.isatty():
            raise SystemExit("Use Terminal for private credential entry.")
        values = [getpass(label + ": ") for label in
                  ("cadence_worker password", "Supabase publishable key", "Publisher password")]
        if not all(values) or not values[1].startswith("sb_publishable_"):
            raise SystemExit("Incomplete credentials.")
        configure(params["project"], values, main, credentials)
        if action == "credentials":
            return
        ensure_editor(params)
        deploy(params["project"], {"host": params["host"], "sslrootcert": params["ca"]},
               update_schedule=True)
        now = datetime.now(ZONE)
        first = now.date() + timedelta(days=int(now.time() >= AT))
        (HOME / "first-day").write_text(first.isoformat())
        plist.parent.mkdir(exist_ok=True, parents=True)
        with plist.open("xb") as stream:
            plistlib.dump(launch_config(ROOT, HOME, sys.executable, paths), stream)
        print("First scheduled brief", first, "08:00 IST")
    if not running:
        subprocess.run(["launchctl", "enable", target], check=True)
        subprocess.run(["launchctl", "bootstrap", domain, str(plist)], check=True)
    print("LaunchAgent loaded. Log:", HOME / "daily.log")


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "start", "stop", "disable", "status",
                                           "credentials", "serve"))
    control(parser.parse_args().action)


if __name__ == "__main__":
    cli()
