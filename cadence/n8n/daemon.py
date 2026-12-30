"""Local Cadence worker for scheduled n8n briefs."""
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

from cadence.editions import DAILY, WEEKLY
from cadence.schedule import DailySchedule
from .power import keep_awake

ZONE = ZoneInfo("Asia/Kolkata")
AT = time(8)
LABEL = "local.cadence.daily-brief"


def due_slot(now, at, first_day, *, edition=DAILY):
    if edition == WEEKLY and now.astimezone(ZONE).weekday() != 5:
        return None
    schedule = DailySchedule(edition.workflow, at, ZONE.key, "local")
    slot = schedule.due(now, "local")
    if slot and slot.scheduled_at.astimezone(ZONE).date() >= first_day:
        return slot
    return None


def first_day_path(home, edition):
    return home / ("weekly-first-day" if edition == WEEKLY else "first-day")


def start_marker(home, day, edition):
    name = edition.request_id(day) if edition == WEEKLY else day.isoformat()
    return home / f"{name}.started"


def dispatch(home, now, first_day, catch_up, execute, *, edition=DAILY):
    """Consume a local wake signal once, even when Supabase is unreachable."""
    slot = due_slot(now, AT, first_day, edition=edition)
    if slot is None:
        return
    marker = start_marker(home, now.astimezone(ZONE).date(), edition)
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
    first = date.fromisoformat((home / "first-day").read_text())
    (home / "ready-pid").unlink(missing_ok=True)
    ensure_editor(params)

    def execute(slot, catch_up):
        print(datetime.now(ZONE).isoformat(), "Scheduled", slot.id, "catch-up", catch_up)
        # Import run code in a fresh interpreter on each dispatch. A loaded
        # LaunchAgent can outlive changes to the Python files in this checkout.
        command = [sys.executable, "-u", "-m", "cadence.n8n.daemon",
                   "run-scheduled", slot.scheduled_at.isoformat()]
        if slot.workflow == WEEKLY.workflow:
            command.extend(("--edition", WEEKLY.prefix))
        if catch_up:
            command.append("--catch-up")
            if previous is not None:
                command.append("--ensure-editor")
        subprocess.run(command, check=True, env={**os.environ, "CADENCE_RESUME_SLOT": slot.id})

    def dispatch_edition(edition, now, waking):
        try:
            eligible = first if edition == DAILY else date.fromisoformat(weekly_start.read_text())
            dispatch(home, now, eligible, waking, execute, edition=edition)
        except subprocess.CalledProcessError as error:
            print(now.isoformat(), edition.title, "exited", error.returncode,
                  "Review the earlier worker log and n8n Executions.")
        except (Exception, SystemExit) as error:
            print(now.isoformat(), edition.title, "dispatch stopped", type(error).__name__,
                  "Check the checkout and launch marker.")

    weekly_start = first_day_path(home, WEEKLY)
    previous = None
    last_day = None
    next_check = None
    (home / "ready-pid").write_text(str(os.getpid()))
    print("Cadence ready | 08:00 Asia/Kolkata | first eligible date", first)
    while True:
        now = datetime.now(ZONE)
        # Wall time includes Mac sleep.
        waking = previous is None or (now - previous).total_seconds() > 35
        if now.time() >= AT and last_day != now.date():
            last_day = now.date()
            next_check = now
            checks_left = 40  # Cover the 30-minute n8n generation wait plus startup time.
            dispatch_edition(DAILY, now, waking)
        if next_check is not None and (now >= next_check or waking):
            from .wake import check_pending

            next_check = None
            # Dispatch may have blocked through sleep or even a date change.
            current = datetime.now(ZONE)
            slot = due_slot(current, AT, first)
            if slot and current.date() == last_day:
                checks_left -= 1
                try:
                    if check_pending(home, params, slot, final=checks_left == 0):
                        next_check = datetime.now(ZONE) + timedelta(minutes=1)
                except (OSError, subprocess.SubprocessError) as error:
                    print("Check the local handoff marker and alerts", slot.id, type(error).__name__)
            # A pending daily handoff takes priority. Recheck the date after recovery.
            if next_check is None and weekly_start.is_file():
                current = datetime.now(ZONE)
                if current.date() == last_day:
                    dispatch_edition(WEEKLY, current, waking)
        previous = now
        sleep(10)


@keep_awake()
def run_scheduled(scheduled_at, catch_up, start_editor, *, edition=DAILY):
    from .keychain import credentials
    from .supabase import HOME, main

    try:
        params = json.loads((HOME / "connection.json").read_text())
        if (HOME / "installed").read_text() != params["project"] or not (HOME / "deployed").exists():
            raise ValueError("Deployment incomplete")
        first = date.fromisoformat(first_day_path(HOME, edition).read_text())
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise SystemExit(f"Scheduled worker setup unavailable ({type(error).__name__}). "
                         "Check the local Supabase deployment and first-day file.") from None
    slot = due_slot(datetime.now(ZONE), AT, first, edition=edition)
    if slot is None or slot.scheduled_at != scheduled_at:
        raise SystemExit("Scheduled request is outside the eligible occurrence.")
    marker = start_marker(HOME, scheduled_at.astimezone(ZONE).date(), edition)
    if not marker.is_file() or marker.read_text() != slot.id:
        raise SystemExit(f"Scheduled request does not match its {edition.prefix} launch marker.")
    if start_editor:
        try:
            ensure_editor(params)
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            raise SystemExit(f"Could not ready local n8n ({type(error).__name__}). "
                             "Check Docker Desktop and run daemon health.") from None
    if catch_up and edition == DAILY:
        # Allow an on-time native trigger to finish enqueuing after wake.
        delay = (slot.scheduled_at - datetime.now(ZONE)).total_seconds() + 25
        if delay > 0:
            sleep(delay)
    try:
        worker, key, publisher = credentials(params["project"])
    except Exception as error:
        raise SystemExit(f"Worker credentials unavailable ({type(error).__name__}). "
                         "Check the login Keychain or run daemon credentials.") from None
    main(None, worker, key, publisher, scheduled=slot, catch_up=catch_up)


def configure(project, values, verify, credentials):
    verify(None, *values, check_only=True)
    credentials(project, values)
    if credentials(project) != values:
        raise SystemExit("Keychain verification failed.")
    print("Keychain readback PASS")


def control(action, *, include_weekly=False):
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
    if action == "refresh-workflows":
        from .worker import worker_lock

        with worker_lock(HOME / "results"):
            subprocess.run(["npm", "--prefix", str(STACK), "run", "build", "--",
                            str(HOME / "scheduled"), "--scheduled"], check=True)
            if include_weekly:
                subprocess.run(["npm", "--prefix", str(STACK), "run", "build", "--",
                                str(HOME / "weekly"), "--weekly"], check=True)
            deploy(params["project"], {"host": params["host"], "sslrootcert": params["ca"]},
                   update_schedule=True, include_weekly=include_weekly)
            weekly_start = first_day_path(HOME, WEEKLY)
            if include_weekly and not weekly_start.exists():
                now = datetime.now(ZONE)
                first = now.date() + timedelta(days=int(now.time() >= AT))
                weekly_start.write_text(first.isoformat())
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
                                           "credentials", "serve", "health", "refresh-workflows",
                                           "run-scheduled"))
    parser.add_argument("scheduled_at", nargs="?", type=datetime.fromisoformat)
    parser.add_argument("--catch-up", action="store_true")
    parser.add_argument("--ensure-editor", action="store_true")
    parser.add_argument("--edition", choices=(DAILY.prefix, WEEKLY.prefix), default=DAILY.prefix)
    parser.add_argument("--include-weekly", action="store_true")
    args = parser.parse_args()
    action = args.action
    if args.include_weekly and action != "refresh-workflows":
        parser.error("--include-weekly requires refresh-workflows")
    if action == "run-scheduled":
        if args.scheduled_at is None or args.scheduled_at.utcoffset() is None:
            parser.error("run-scheduled requires a scheduled instant with its time zone")
    elif args.scheduled_at is not None or args.catch_up or args.ensure_editor or args.edition != DAILY.prefix:
        parser.error("scheduled arguments require run-scheduled")
    if action == "health":
        from .health import report_health
        raise SystemExit(report_health())
    try:
        if action == "run-scheduled":
            edition = WEEKLY if args.edition == WEEKLY.prefix else DAILY
            return run_scheduled(args.scheduled_at, args.catch_up, args.ensure_editor, edition=edition)
        control(action, include_weekly=args.include_weekly)
    except ImportError as error:
        name = error.name or ""
        module = f" ({name})" if name.startswith("cadence.") and all(
            part.isidentifier() for part in name.split(".")) else ""
        print(f"Cadence could not load a required module{module}. "
              "Check that the checkout and virtual environment match, then run daemon health.")
        raise SystemExit(1) from None


if __name__ == "__main__":
    cli()
